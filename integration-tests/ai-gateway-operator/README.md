# ai-gateway-operator integration test

Konflux group integration test for [ai-gateway-operator](https://github.com/opendatahub-io/ai-gateway-operator).

## Pipeline

`pr-group-testing-pipeline.yaml` — Tekton `Pipeline` `odh-pr-test-ai-gateway-operator`.

Provisions an ephemeral Hypershift cluster (EaaS), exports `AI_GATEWAY_OPERATOR_IMAGE` from the
composite snapshot, and runs `./test/e2e/scripts/prow_run_ai_gateway_operator_test.sh` in the
PR source repo. The script deploys the operator and runs the Go e2e suite (`make test-e2e-run`).

`audit-snapshot` fails if the snapshot image was not built from the PR's latest commit, so a
green run always means the PR's own code was tested.

## Trigger

PAC `PipelineRun` in ai-gateway-operator repo:

`.tekton/ai-gateway-operator-group-test.yaml`

Also mirrored here:

`pipelineruns/ai-gateway-operator/ai-gateway-operator-group-test.yaml`

- It runs only on the `/group-test` comment (`on-cel-expression: event == "group-test"`, `on-comment: "^/group-test$"`), on PRs to `main` and `stable`.
- The PR build sets `enable-group-testing: "true"`, so the bot posts `/group-test` once it succeeds. The group test then picks up the PR's own image. Comment `/group-test` by hand to re-run it.
- PRs that only touch docs, `*.md`, `.github/` and similar files skip the build, so they skip the group test too.

## Image tags

| Build | Tag |
| --- | --- |
| PR to `main` or `stable` | `odh-pr`, `odh-pr-<commit>`, `odh-pr-<PR number>` |
| Push to `main` | `latest` |
| Push to `stable` | `odh-stable` |

## Konflux component

`ai-gateway-operator-group` under `group-testing` application — see
`gitops/integration-testing-prerequisites.yaml`.

## Task image

Uses `quay.io/rhoai/rhoai-task-toolset:go-its` (Go, kubectl and podman; the suite is Go).

## Artifacts

The e2e step writes `$ARTIFACT_DIR/prow.log` (full script output), `e2e-test-output.log` and
`probe.log`. Operator namespace diagnostics land under `$ARTIFACT_DIR/operator-namespace/` and
must-gather output under `$ARTIFACT_DIR/gather-openshift/`.
