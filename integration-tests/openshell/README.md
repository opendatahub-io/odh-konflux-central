# OpenShell version-image E2E tests

This lane tests published `vX.Y.Z-rhaiv.N` gateway, supervisor, and sandbox
images with the `odh-stable` E2E build from the **same source commit**. All four
images are pinned by digest. The default selection is `smoke` on amd64;
`tier1`, `tier2`, and `tier3` are accepted.

This is runtime qualification. The test CLI is bundled in the pinned E2E image,
so its artifact identity is that runner's digest. The separately published
`odh-openshell-cli` container and interactive UI/dashboard are not qualified by
this lane. The public `qualification_scope` records those boundaries; a passing
runtime result does not establish qualification of every release artifact.

## Execution

1. One suspended-by-default CronJob scans successful component-build Snapshots
   every two minutes. It accepts runtime version-tag pushes and E2E `main`
   pushes from `opendatahub-io/openshell`, retaining their build/Snapshot
   provenance in immutable ConfigMaps independently of source-object pruning.
2. Once a complete same-commit group exists, the coordinator checks Quay
   availability and current runtime version-tag digests. When a runtime tag has
   multiple recorded build digests, its live Quay tag selects the matching retained
   evidence; Snapshot creation order does not decide which digest is current.
   An unrecorded live digest or mixed source commits waits for matching build
   evidence. Runtime tags are checked again before dispatch. Historical recorded
   `odh-stable` digests remain eligible after that moving tag advances. Runners
   are checked newest first; an unavailable digest can fall back to another
   available amd64 digest from the exact same source commit. Registry request
   failures and malformed responses are logged per version so other versions can
   still dispatch. Single-platform manifests are checked through their config
   blobs; both an image index and a single-platform image must support linux/amd64.
3. The coordinator stores an immutable image group and launches a standalone
   PipelineRun with its group ID. Preparation fetches and validates that exact
   group, downloads reviewed code, and installs reporting dependencies before
   provisioning. Attempt UIDs live in the group's metadata annotations; a
   temporary run finalizer supports recovery after uncertain API responses.
   Pending workers are recovered before selecting new image groups or checking tags.
   Each run uses one PVC with `config/` and `reports/` directories and at most one
   PVC-backed workspace per task. Preparation creates the directories before tests
   mount only `reports/`; reporting can initialize `config/` if preparation failed.
4. The pinned shared Test Platform task provisions an ephemeral HyperShift
   OpenShift cluster through OpenShift CI/Prow. The prerequisite task installs
   Red Hat Agent Sandbox v0.9.0 using the `redhat-operators` catalog, channel
   `preview-0.9`, and a manual Subscription in `agent-sandbox-system`. It approves
   only the exact v0.9.0 CSV plan and verifies Red Hat images, rollouts, CRDs,
   and API readiness.
5. The pinned E2E image deploys standalone OpenShell using its bundled Helm
   chart and explicit `GATEWAY_IMAGE`, `SUPERVISOR_IMAGE`, and `SANDBOX_IMAGE`
   overrides. Selections run sequentially and stop on failure. The workload
   account receives only test-cluster credentials, without tenant API access.
6. Independent final tasks request deletion of claims owned by this run and
   report results. Cleanup has no publisher/registry Secret or PVC dependency.
   Reporting independently bootstraps pinned code and dependencies, reconstructs
   an error record from the immutable group if preparation failed, waits for the
   cleanup receipt, freezes the record, exports generated results through the
   shared OCI exporter script, emits `TEST_OUTPUT`, and publishes the version YAML.
   Oversized reports or staging failures skip
   upload and publish an `error` summary. Missing registry credentials also skip
   upload and publish an `error`; a passing result requires a credentialed upload.
   Git retries reuse the frozen record.

Preparation, reporting, and cleanup use `openshell-version-control`; only the
provisioning task uses the shared `konflux-integration-runner`. Claim cleanup
permissions are bound to the dedicated account, and its task filters owner UIDs.

The PR group-snapshot task supports PR tags and stable fallbacks, which do not
satisfy this lane's version/same-commit contract. The shared deprovision task
requires ready-cluster results, so UID-based cleanup also covers provisioning
failures before those results exist. The runs do not validate an unrelated
application Snapshot or automatically gate release promotion.

## Tenant setup and qualification

Apply `onboarding.yaml` through the authoritative tenant GitOps repository:

1. Pin `config-revision` to the reviewed central commit. Install its service
   accounts/RBAC and keep the CronJob suspended during qualification.
   `konflux-integration-runner` retains its existing provisioning permissions.
2. Supply `openshell-results-publisher` with a `token` key granting Contents
   read/write access to `opendatahub-io/odh-build-metadata`, branch `early-gate`.
   Supply `odh-registry-secret` with `.dockerconfigjson` granting write access to
   `quay.io/opendatahub/odh-ci-artifacts`.
3. Qualify actual build Snapshot metadata, collection/dispatch, tenant admission,
   provisioning, OLM readiness, failed tests, unavailable publisher credentials,
   cancellation, publication, and actual cluster destruction. Unsuspend through
   GitOps after qualification. The manifests use the `appstudio.redhat.com`
   Snapshot API; API migrations require matching RBAC and selector changes.

Snapshot retention must cover the scan interval and expected coordinator outages.
Evidence pruned before collection requires a fresh successful build or reviewed
provenance migration; registry labels alone do not qualify an image. Retain the
build/group ConfigMaps independently of PipelineRun retention and monitor CronJob
failures and namespace quotas. Already-dispatched groups remain deduplicated
after worker pruning. For a deliberate rerun, execute
`python3 /code/coordinator.py --version <version> --attempt 2` in the coordinator
Job environment after it downloads the pinned code.
Choose the next unused attempt number for the group on subsequent reruns;
reusing a recorded number does not launch another worker, even after pruning.
Suspend the CronJob to stop new work; existing workers can finish and publish.

Test clusters need OLM, the Red Hat catalog, and pull access to `registry.redhat.io`.
The coordinator needs Quay API and registry-blob access. Preparation needs
GitHub/Python package-index access. Reporting uses GitHub and a
version-and-hash-pinned PyYAML wheel from the package CDN with `--no-index`, so a
persistent package-index outage does not prevent error publication. The shared OCI
exporter definition is Git-pinned, and its toolbox image is pinned by digest.
Upload preparation validates credentials and stages that script; optional Secret
directory mounts let failure reporting run when registry credentials are absent.
Cancellation and infrastructure failures can interrupt final tasks; inspect
outstanding claims. A deletion request does not prove destruction has completed.

## Published test summary

One file per version is committed to `odh-build-metadata`'s `early-gate` branch:

```text
openshell/v0.1.8-rhaiv.2/early-gate-test-summary.yaml
```

The schema-v1 YAML uses Early Gate's `test_summary` fields: `Failed`, `Passed`,
`Skipped`, and `Total`. `Failed` includes JUnit failures and errors. It also
records status, run correlation ID, timestamps, source/configuration commits,
scope, all four image digests, Agent Sandbox readiness, cleanup-request status,
and the OCI artifact reference. `environment` records the selected
`requested_openshift_version` and `cluster_profile`; successful installation adds
the `openshift_version` reported by ClusterVersion. A supplied `job_url` is retained.

Each tier reads `agent-ops_xunit.xml`, which combines Rust and Python results.
Historical E2E images can supply `e2e-odh-<tier>-xunit.xml` when the new file is
absent. An invalid or empty new report fails qualification without falling back
to an older report; only one merged report per tier contributes to the counts.

`passed` requires ready prerequisites, complete successful reports/exits, a
positive passed count, successful pipeline execution, requested cleanup, and
uploaded artifacts. `failed` denotes JUnit failures/errors; `error` denotes
infrastructure or incomplete evidence. Missing summaries provide no test evidence.
Reruns replace the file, including failures; older completions cannot replace a
newer run, ordered by PipelineRun creation time rather than task start time.
Timestamp ties preserve the existing summary because their relative creation
order is unknown; attempt numbers do not imply creation order.
Git history retains earlier publications. Consumers fetch the known
version path and match runtime digests, environment, and qualification scope.
OCI storage has requested 30-day retention. Staging supplies only the public-field
summary plus generated JUnit: tier names, numbered anonymous cases, and outcomes.
Raw stdout/stderr, HTML, arbitrary JSON/text, original case names, failure messages,
properties, and system output are excluded. Staging removes earlier contents;
the shared exporter scans the generated files and adds its scanner diagnostics. Full logs
and reports remain in the Konflux logs/workspace under tenant retention policies.
The Git summary excludes credentials, raw output, case names, and internal group data.

## Verification

```shell
uv run --no-project --with-requirements integration-tests/openshell/requirements.txt python -m unittest discover -s integration-tests/openshell/tests -v
uv run --no-project --with yamllint yamllint -s integration-tests/openshell
```

Tests cover provenance, late builds/source pruning, exact group inputs, dispatch
recovery, OLM readiness, reports, independent cleanup, and publication retries.
They do not establish native tenant admission or cloud lifecycle qualification.
