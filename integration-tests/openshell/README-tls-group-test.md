# OpenShell Group Integration Test

This directory contains the Konflux **group** integration test **Pipeline** for OpenShell
(AgentOps), plus supporting files.

## Repositories

- **Pipeline config:** [opendatahub-io/odh-konflux-central](https://github.com/opendatahub-io/odh-konflux-central)
- **Tested project:** [opendatahub-io/openshell](https://github.com/opendatahub-io/openshell)

## Pipelines

### `pr-group-testing-pipeline.yaml`

Tekton **`Pipeline`** (`metadata.name: odh-pr-test-openshell`). It provisions an
**ephemeral Hypershift** cluster on AWS (EaaS), deploys the OpenShell gateway Helm chart
using **both** `odh-openshell-gateway-ci` and `odh-openshell-supervisor-ci` images that
belong to the **same pull request** (composite snapshot), and runs the tls-scanner
PQC readiness check against the deployed gateway.

**How it is triggered**

- PAC `PipelineRun` [`openshell-group-test.yaml`](../../pipelineruns/openshell/openshell-group-test.yaml)
  resolves this file from `odh-konflux-central`. The same file also lives in
  `opendatahub-io/openshell` under `.tekton/openshell-group-test.yaml` (Pipelines-as-Code
  only watches the tested repository's `.tekton/` directory).
- It runs only on the `/group-test` comment (`on-cel-expression: event == "group-test"`,
  `on-comment: "^/group-test$"`).
- The `odh-openshell-gateway-ci` and `odh-openshell-supervisor-ci` PR builds set
  `enable-group-testing: "true"`, so the bot posts `/group-test` once they succeed.
  The group test then picks up the PR's own images. Comment `/group-test` by hand to
  re-run it.

**Image tags**

| Build | Tag |
| --- | --- |
| PR to `main` | `odh-pr`, `odh-pr-<commit>`, `odh-pr-<PR number>` |
| Push to `main` | `latest` |
| Push to `stable` | `odh-stable` |

When the `odh-pr-<PR number>` tag is missing (for example when only one component
changed), the snapshot generator falls back to `odh-stable` for that component.

**Parameters**

| Parameter | Role |
| --- | --- |
| `group-components` | JSON map of Konflux component names to Quay repositories; fed into snapshot generation. |
| `oci-artifacts-repo` | OCI artifact repository for collected test output (default `quay.io/opendatahub/odh-ci-artifacts`). |
| `artifact-browser-url` | Base URL passed into the PR comment stepaction for browsing published artifacts. |
| `gather-on-success` | When `"true"`, run must-gather even if deploy/TLS pass (default `"false"`). |
| `tls-scanner-image` | Quay scanner image (default `quay.io/opendatahub/tls-scanner:latest`; override with a digest to pin). |
| `tls-scan-namespaces` | Namespace filter (default `openshell`, the release namespace). |

**Task flow (high level)**

1. **`generate-snapshot`** — builds a **composite snapshot** JSON listing images and git
   metadata for every component in `group-components` (rhoai-konflux
   `generate-snapshot-for-group-testing` task).
2. **`audit-snapshot`** — verifies each component row has non-empty image, `git.commit`,
   and `git.url`; writes PR fields from PAC annotations/labels.
3. **`provision-cluster`** — EaaS Hypershift cluster (`m5.2xlarge`), same build-definitions
   stepactions as other ODH integration tests.
4. **`e2e-openshell-openshift`** (timeout **1h30m**, shared by deploy, TLS, and must-gather) —
   fetch kubeconfig, **clone** `openshell` using PAC **source-repo-url** and
   **source-branch**, export snapshot images via `jq`, install Helm, install the upstream
   agent-sandbox CRDs/controller via the repo's own `e2e/support/install-agent-sandbox.sh`
   (**`deploy-openshell`**), then **`tls-pqc-scan`** (skips with exit 0 when the deploy
   failed). `ARTIFACT_DIR` holds junit/html, `tls-scanner/`, and must-gather output.
   **`deploy-openshell`** / **`tls-pqc-scan`** use **`onError: continue`** so must-gather
   and git-push still run; **`fail-if-needed`** checks deploy + `tls-scan-status` after
   artifacts upload.
5. **`must-gather`** — plain OpenShift must-gather under `ARTIFACT_DIR`
   (also `onError: continue`), skipped on success unless `gather-on-success` is `"true"`.
6. **`git-push-artifacts`** — stages `ARTIFACT_DIR` into
   `opendatahub-io/odh-build-metadata` branch `ci-artifacts` under
   `test-artifacts/<pipelinerun-name>` (`secure-git-push` stepaction).
7. **`finally` → `push-ci-artifacts-and-update-pr`** — sparse-clone that path, **push OCI**
   (`secure-push-oci` + `odh-registry-secret`), **comment on the PR**
   (`pull-request-comment`), **delete** the transient directory under `test-artifacts/`
   (`cleanup-git-repo`).

### TLS / PQC after deploy

Step **`tls-pqc-scan`**: if **`deploy-and-e2e-status`** is not `success`, logs skip and
exits 0 (`tls-scan-status=skipped`). Otherwise clone
[opendatahub-io/tls-scanner](https://github.com/opendatahub-io/tls-scanner) `main`, run
**`python -m tls_scanner.deploy`** with **`--pqc-check`**. TLS failures exit non-zero
(step marked failed); **`tls-scan-status=success`** only on pass.

The deploy uses the chart's `ci/values-skaffold.yaml` + `ci/values-openshift-scc.yaml`
overlays with `server.disableTls=false` and the snapshot's image digests. No OIDC,
PostgreSQL, or OpenShift Route is configured: tls-scanner probes pods directly, and the
gateway only needs its TLS listener up (OIDC is optional in the gateway server). This
matches the deployment shape used by the openshift-ci
`openshell-gateway-tls-scanner` presubmit ([openshift/release#90242](https://github.com/openshift/release/pull/90242)).

## Metadata

This group pipeline does **not** use
[`test_metadata.yaml`](https://github.com/konflux-ci/integration-examples/blob/main/tasks/test_metadata.yaml)
from `konflux-ci/integration-examples`. Snapshot and git context come from
**`generate-snapshot`**, **`audit-snapshot`**, and **Pipelines-as-Code** annotations on
the `PipelineRun`.
