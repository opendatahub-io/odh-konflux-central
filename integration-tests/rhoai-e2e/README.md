# rhoai-e2e Integration Test Scenario

End-to-end Konflux integration test for [RHOAI](../../doc/contributing-konflux-testing-rhoai.md#rhoai) operator installation via [OLM](../../doc/contributing-konflux-testing-rhoai.md#olm). Provisions an ephemeral [HyperShift](../../doc/contributing-konflux-testing-rhoai.md#hypershift) cluster using OpenShift CI [`provision-ephemeral-cluster`](https://github.com/openshift/konflux-tasks/tree/main/tasks/provision-ephemeral-cluster/0.1), installs the operator from the [FBCF](../../doc/contributing-konflux-testing-rhoai.md#fbc--fbcf) catalog image in the Konflux [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot), verifies the [CSV](../../doc/contributing-konflux-testing-rhoai.md#csv) reaches `Succeeded`, then runs [BVT](../../doc/contributing-konflux-testing-rhoai.md#bvt) (`opendatahub-tests` `cluster_health` and `operator_health` markers).

**Operational runbook** (ephemeral OpenShift CI vs external kubeconfig, tenant secrets, `maas_billing` prereqs, trigger/watch): [contributing guide](../../doc/contributing-konflux-testing-rhoai.md) and [Triggering](#triggering) below. This README focuses on pipeline architecture and in-tree files.

**Terms and abbreviations:** [BVT](../../doc/contributing-konflux-testing-rhoai.md#bvt), [CSV](../../doc/contributing-konflux-testing-rhoai.md#csv), [EPHC](../../doc/contributing-konflux-testing-rhoai.md#ephc), [FBC / FBCF](../../doc/contributing-konflux-testing-rhoai.md#fbc--fbcf), [HyperShift](../../doc/contributing-konflux-testing-rhoai.md#hypershift), [IDMS](../../doc/contributing-konflux-testing-rhoai.md#idms), [OLM](../../doc/contributing-konflux-testing-rhoai.md#olm), [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot), [ITS](../../doc/contributing-konflux-testing-rhoai.md#its), [full glossary](../../doc/contributing-konflux-testing-rhoai.md#terms-and-abbreviations) ([DBus](../../doc/contributing-konflux-testing-rhoai.md#dbus), [DSC](../../doc/contributing-konflux-testing-rhoai.md#dsc), [HCCO](../../doc/contributing-konflux-testing-rhoai.md#hcco), [MCO](../../doc/contributing-konflux-testing-rhoai.md#mco), …).

## Test layers

| Layer                   | Path / entry                                                     | Runs on                                    | Purpose                                              |
| ----------------------- | ---------------------------------------------------------------- | ------------------------------------------ | ---------------------------------------------------- |
| **Konflux integration** | `integration-tests/rhoai-e2e/` (Tekton pipeline, `rhoai_e2e.py`) | Live cluster (EPHC or external kubeconfig) | Operator install, BVT, per-component pytest gates    |
| **Pipeline unit tests** | `unit_tests/` (`pytest.ini` → `testpaths = unit_tests`)          | Developer machine / CI (no `oc`)           | CLI parsing, Tekton step logic, catalog/plan helpers |
| **opendatahub-tests**   | Cloned at runtime into test image                                | Cluster under test                         | Actual product pytest (`tests/workbenches/`, …)      |

**Naming:** repo directories use **kebab-case** (`integration-tests/`); importable Python packages use **snake_case** (`unit_tests/`, `steps.*`, `runners.*`, `suite.*`). Do not rename `integration-tests/` to match pytest style - the names refer to different layers.

## Directory layout

| Path                                 | Role                                                                                                                |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------- |
| [`tekton/`](tekton/)                 | Tekton pipelines, tasks, ITS, shell scripts (`python -m steps.*` / `runners.*` from YAML)                           |
| [`steps/`](steps/)                   | Tekton step entrypoints (`write_pipeline_test_flags`, `summarize_test_output`, diagnostics, …)                      |
| [`runners/`](runners/)               | Test orchestration (BVT, per-component pytest/golang/Cypress) and [`runners/cli/`](runners/cli/) for `rhoai_e2e.py` |
| [`runners/report/`](runners/report/) | JUnit aggregation, Slack, PipelineRun summary, artifact URLs                                                        |
| [`install/`](install/)               | OLM install, pull secret, dependency operators, DSC policy                                                          |
| [`suite/`](suite/)                   | Catalog, plan, phases, constants, tests-config parsing                                                              |
| [`k8s/`](k8s/)                       | `oc` helpers, external kubeconfig, cluster probes                                                                   |
| [`components/`](components/)         | Component-specific prereqs (e.g. `maas_billing/`)                                                                   |
| [`config/`](config/)                 | Phase config, smoke catalog, DSC install map, example Snapshot/PipelineRun                                          |

**Test artifacts:** JUnit and logs land in **`tests-payload/results/`** on the Tekton `tests-shared` workspace (created at runtime, not a source tree directory).

## Pipeline flow

Phases: **setup → cluster/install → prepare → test gates → report**.
`SCRIPTS_REPO` is cloned once in **`parse-pipeline-tests`** into **`tests-shared/scripts-repo`**; later tasks read that PVC. Entry is a Konflux [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot) (ITS auto) or a direct CLI / **`--run-its`** PipelineRun (see [Triggering](#triggering)).

```mermaid
flowchart TD
  classDef setup fill:#3B82F6,stroke:#1D4ED8,color:#fff,font-weight:bold
  classDef ephc fill:#F97316,stroke:#C2410C,color:#fff,font-weight:bold
  classDef external fill:#8B5CF6,stroke:#5B21B6,color:#fff,font-weight:bold
  classDef install fill:#06B6D4,stroke:#0E7490,color:#fff,font-weight:bold
  classDef tests fill:#10B981,stroke:#065F46,color:#fff,font-weight:bold
  classDef report fill:#22C55E,stroke:#15803D,color:#fff,font-weight:bold

  parse["Parse test flags<br/>clone scripts repo"]:::setup
  conforma["Wait for Conforma<br/>min version + EC gate"]:::setup
  extract["Extract FBC image"]:::setup

  ephcProv["Provision OpenShift CI HyperShift"]:::ephc
  ocp["Stage ephemeral kubeconfig"]:::ephc

  extReady["Use external cluster"]:::external
  cleanup["Optional external cleanup"]:::external

  deps["Install dependency operators"]:::install
  op["Install RHOAI"]:::install
  verify["Verify operator ready"]:::install

  prepare["Prepare test suite"]:::tests
  bvt["Run BVT health checks"]:::tests
  smoke["Run component tests"]:::tests
  finalize["Finalize test results"]:::tests

  diag["Collect diagnostics"]:::report
  publish["Publish results"]:::report

  structural["FBC structural tests<br/>(ITS default / onError continue)"]:::setup

  parse --> conforma --> extract
  extract --> structural
  structural --> ephcProv --> ocp
  structural --> extReady --> cleanup
  ocp --> deps
  cleanup --> deps
  extReady --> deps
  deps --> op --> verify --> prepare --> bvt --> smoke --> finalize
  finalize --> diag
  finalize --> publish
```

**Legend:** blue setup · orange ephemeral HyperShift · purple external · cyan install · green tests/report.
Skipped nodes are normal: ephemeral vs external vs test-only `PRODUCT` (empty), Conforma **skip**, or a **`COMPONENTS`** subset.

## What it does

1. **parse-pipeline-tests** - runs first; shallow-clones `SCRIPTS_REPO_*` into **`tests-shared/scripts-repo`** (once per PipelineRun), then runs [`steps/write_pipeline_test_flags.py`](steps/write_pipeline_test_flags.py) with params **`TEST_GATES`** (default `bvt,smoke`), **`COMPONENTS`**, [`config/rhoai-e2e-tests-config.yaml`](config/rhoai-e2e-tests-config.yaml), and [`config/rhoai-e2e-components-smoke.yaml`](config/rhoai-e2e-components-smoke.yaml) to set Tekton results (`RUN_SMOKE`, `RUN_BVT`, `RUN_MINIMAL_DEPS`, `RUN_OPENDATAHUB_TESTS`, …). Downstream tasks read the same checkout from the PVC.
2. **wait-for-conforma** - **`runAfter`** **`parse-pipeline-tests`**; for **`PRODUCT=rhoai`** ITS auto-runs, skips e2e when the triggering Snapshot PAC metadata shows a catalog line below **`MIN_RHOAI_VERSION`** (default `3.5`, e.g. `rhoai-2.25` patches on `rhoai-fbc-fragment-ocp-421`). Then polls Enterprise Contract (conforma) PipelineRuns on the same Konflux [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot). Sets **`CONFORMA_GATE=pass|skip`** (`WAIT_FOR_CONFORMA`, default `true`; bypass when test-only `PRODUCT` (empty) or no snapshot). **`skip`** is written for the intentional below-min-version path and also when conforma fails or times out (detail distinguishes the reason). On intentional below-min-version **skip**, install/smoke tasks are skipped via Tekton `when`, the PipelineRun stays **Succeeded**, and Konflux shows a yellow **Test output** warning (`TEST_OUTPUT.result=WARNING`). On conforma **fail** or **timeout**, install/smoke are still skipped, but **`publish-results`** fails **`check-requested-gates-ran`** so requested **`TEST_GATES`** cannot finish green without running. On **pass**, the pipeline continues normally. In-tree EPHC ITS keep the pipeline default **`WAIT_FOR_CONFORMA=true`** (see **Conforma before e2e** below); only `its-e2e-konflux-rhoai1-ocp50.yaml` (**`override`** K-R1 ITS) and **CLI direct** / **`--run-its`** set **`WAIT_FOR_CONFORMA=false`**. When the param is **unset**, the pipeline default remains **`true`** (in-pipeline poll).
3. **extract-fbcf-image** - **`runAfter`** **`wait-for-conforma`**; reads scripts from **`tests-shared/scripts-repo`**. Extracts the [FBC](../../doc/contributing-konflux-testing-rhoai.md#fbc--fbcf) `containerImage` for `RHOAI_FBC_NAME` from the Konflux [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot) (or writes `n/a` when **test-only `PRODUCT` (empty)**).
4. **validate-fbc-structural** _(when **`FBC_STRUCTURAL=true`**)_ - Jenkins `rhoai-structural-tests` wrap: clone `rhoai-releases`, `make update-release` with the snapshot FBC digest, `make test` (bats). All **`tekton/its/`** ITS set **`FBC_STRUCTURAL=true`**. **`runAfter`** **`extract-fbcf-image`**; **`onError: continue`** so a red catalog still starts EPHC / external cluster. CLI **`--structural`** also sets the flag and requires **`--rhoai-version`** (CLI-direct snapshots often have no PAC catalog line). Pipeline param default remains **`false`** when triggering without an ITS.
5. **resolve-oci-releases** / **provision-ephemeral-cluster** - resolve OCP minor from `OCP_VERSION_PREFIX` or `RHOAI_FBC_NAME`, then provision an ephemeral [HyperShift](../../doc/contributing-konflux-testing-rhoai.md#hypershift) cluster via OpenShift CI [`provision-ephemeral-cluster`](https://github.com/openshift/konflux-tasks/tree/main/tasks/provision-ephemeral-cluster/0.1) (`hypershift-hostedcluster-workflow`, cluster profile **`aws-konflux-prod`**, `HOSTED_MANAGEMENT_CLUSTER` **`hosted-mgmt2`**, `OCP_RELEASE_CHANNEL` `stable`/`candidate`/`nightly`, `IMAGE_CONTENT_SOURCES` `registry.redhat.io/rhoai` → `quay.io/rhoai`). OpenShift CI provision (KONFLUX-15294).
6. **stage-ephemeral-kubeconfig** - copies the OpenShift CI kubeconfig Secret onto **`tests-shared`** for **`install-dep-operators`** and pytest; echoes **`ocpMinor`** / **`ocpChannel`** from **`resolve-oci-releases`**.
7. **install-dep-operators** _(when **`RUN_INSTALL_DEP_OPERATORS=true`** from `parse-pipeline-tests`)_ - unified EPHC + external task ([`tekton/tasks/task-install-dep-operators.yaml`](tekton/tasks/task-install-dep-operators.yaml)); on EPHC copies kubeconfig from **`tests-shared`** (staged by **`stage-ephemeral-kubeconfig`**), on external fetches from the tenant secret. Scripts from **`tests-shared/scripts-repo`**; clones **`OLMINSTALL_REPO_*`** into the task pod. Runs upstream olminstall **`setup-dependencies.sh`** (`-M` by default), pins RHCL CSV from the olminstall manifest, runs **`post-install-rhcl-operator.sh`**, then Serverless sidecars when selected. With **`INSTALL_DEPENDENCIES=true`** (`--install-dependencies` on **test-only (omit `--product`)**), also runs **`prepare-component-cluster`** (DSC, MaaS gateway, LDAP, dashboard route, …) in the same task. **Fails** when MaaS/smoke-selected deps cannot be recovered; on **product install** without MaaS smoke, partial dependency issues **warn and succeed** so **`install-rhoai`** can run and **`verify-operator-ready`** gates dashboard readiness.
8. **install-operator** - unified EPHC + external task (`install-rhoai`); **`runAfter`** **`install-dep-operators`** (skipped when **`RUN_INSTALL_DEP_OPERATORS=false`**). Scripts from **`tests-shared/scripts-repo`**; clones **`OLMINSTALL_REPO_*`**; patches pull secret, runs [`install/install_and_verify.py`](install/install_and_verify.py).
9. **verify-operator-ready** - Jenkins **`verifyDashboardRoute`** parity ([`tekton/tasks/task-verify-operator-ready.yaml`](tekton/tasks/task-verify-operator-ready.yaml)): wait for **all cluster Deployments** (`oc wait` parallel, 3 min), **`DashboardReady`**, and gateway HTTP preflight after **`install-rhoai`** or **`external-cluster-ready`**. Runs only when **`CONFORMA_GATE=pass`** and a workload cluster is configured (`PRODUCT` + `CLUSTER_SOURCE`); no **`TEST_GATES`** / **`RUN_OPENDATAHUB_TESTS`** gate. Skips cleanly for **test-only `PRODUCT` (empty)** with no kubeconfig (snapshot-only). Stages **`odh-dashboard-url.txt`** for component prepare.
10. **opendatahub-tests-prepare** _(when `RUN_OPENDATAHUB_TESTS=true`)_ - fetch and stage kubeconfig (EPHC or external), `opendatahub-tests` image resolve; when **`RUN_COMPONENT_TESTS`** (smoke and/or tier1): component plan export and, unless **`RUN_COMPONENT_CLUSTER_PREP_IN_DEP_OPERATORS=true`**, cluster prereqs in **`prepare-components-prerequisites-*`** (reuses dashboard URL from **`verify-operator-ready`** when present). A **`finally`** step resolves the component run flags (**`RUN_SMOKE_*`**, published as task results) so unselected or version-unsupported components are grey-skipped; all-false fallback when no plan was exported. Scripts from **`tests-shared/scripts-repo`**. **Hard-stops** the pipeline on failure.
11. **bvt-health-checks** _(when `RUN_BVT=true`)_ - `cluster_health` / `operator_health` only (not per-component). **`runAfter`** **`opendatahub-tests-prepare`**; must pass before component smoke (**no** `onError: continue`).
12. **test-<component>\*** _(when `RUN_COMPONENT_TESTS=true`)_ - **one pipeline task per component** (separate Konflux DAG node each). **`runAfter`** serial catalog order: first selected smoke waits on **`opendatahub-tests-prepare`** + **`bvt-health-checks`**; each later catalog task waits on the previous one. With a **`COMPONENTS`** subset, unselected tasks are skipped via **`when:`** and do not block selected smokes. Konflux still lists every catalog **`test-*`** node; unselected ones appear grey/skipped. Each task runs **one pytest session** for all selected component phases (`smoke`, `tier1`, or both) via combined `-m` markers from the catalog, not separate Tekton cycles per phase. **`onError: continue`** so one failed component does not block the next. **`test-finalize`** **`runAfter`** the last catalog task only (also **`onError: continue`**); emits aggregate **`TEST_OUTPUT`**; **`publish-results`** uploads **`tests-payload/`** once.
13. **`publish-results`** - `finally` task (parallel with **`collect-diagnostics`**): OCI upload, Konflux UI summary, Slack, and pipeline `TEST_OUTPUT`.
14. **collect-diagnostics** _(when **`CONFORMA_GATE=pass`** and the target cluster was reachable)_ - RHOAI triage (status, events, since-window logs, issues summary), DSC/OLM dumps.

### Konflux UI: PipelineRun results, task logs, and files on the step pod

- **PipelineRun / TaskRun logs:** Open your application → **Pipeline runs** (or activity / pipelines for your tenant), select the run, then open individual **tasks** / **steps** to stream logs ([Konflux user flows vary slightly by deployment](https://konflux-ci.dev/docs/getting-started/)).
- **Tekton results surfaced in the UI:** Integration pipelines often expose standard **`TEST_OUTPUT`** and similar task results; Konflux [documents](https://konflux-ci.dev/docs/testing/integration/standardized-outputs/) that task-level results appear when you **click the task name** and inspect the details panel.
- **Pipeline-level results:** The **`PipelineRun` → Results / Summary** area shows values wired under `spec.results` (when emitted); some references are omitted when the source task was skipped.
- **publish-results task Results (Konflux):** Open **publish-results** → **Details** → **Results** for **`TEST_OUTPUT`**, **`ARTIFACTS_URL`**, **`RUN_SUMMARY`**, **`CLUSTER`**, and **`OPERATOR_VERSION`**.
- **JUnit in the shared artifact browser:** After tests complete, **`publish-results`** pushes matching JUnit and logs from **`tests-payload/results/`** to **`quay.io/opendatahub/odh-ci-artifacts`** under **`…/<PipelineRun>/test-payload-results/`** (patterns in [`config/rhoai-e2e-tests-config.yaml`](config/rhoai-e2e-tests-config.yaml) **`artifactUpload`**). Tool binaries such as staged **`oc`** are not uploaded.

- **Large files on the pod filesystem:** Files written only inside the pod (**`/artifacts/*.xml`**, etc.) are **not automatically downloadable as blobs from the Konflux UI** unless a task publishes them as a Tekton **result** (size-limited) or copies them to external storage. **`collect-diagnostics`** publishes **`<product>-diagnostic-<datetime>.log`** via **`tests-payload/results/`** and OCI upload. In practice you rely on **step logs**, the artifact browser, or copy from the pod while it still exists. **Uncertainty:** Red Hat hosted Konflux builds evolve - confirm the exact panel labels (**Pipeline run**, **Task runs**, **Results**) in your tenant.

## Files

| File                                                                                                                                                                 | Purpose                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [`tekton/pipelines/rhoai-e2e-pipeline.yaml`](tekton/pipelines/rhoai-e2e-pipeline.yaml)                                                                               | Tekton pipeline: setup → cluster/install → prepare → test gates → `finally` reporting                                                                                                                                                                                                                                                                                                                                                                                               |
| [`tekton/tasks/task-validate-fbc-structural.yaml`](tekton/tasks/task-validate-fbc-structural.yaml)                                                                   | Jenkins `rhoai-structural-tests` wrap (`make update-release` + `make test`); ITS **`FBC_STRUCTURAL=true`**; pipeline **`onError: continue`**                                                                                                                                                                                                                                                                                                                                        |
| [`tekton/tasks/task-bvt-health-checks.yaml`](tekton/tasks/task-bvt-health-checks.yaml)                                                                               | BVT `cluster_health` + `operator_health` pytest (or placeholder when test-only `PRODUCT` (empty))                                                                                                                                                                                                                                                                                                                                                                                   |
| [`tekton/tasks/task-component-pytest.yaml`](tekton/tasks/task-component-pytest.yaml)                                                                                 | One component pytest step (`test-*` pipeline tasks; `component-test-plan.json`)                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`tekton/tasks/task-test-finalize.yaml`](tekton/tasks/task-test-finalize.yaml)                                                                                       | Aggregate component `TEST_OUTPUT` and gate rows (`BVT_GATE`, `SMOKE_GATE`, `TESTS_SUMMARY`), then run `check-pipeline-test-gate` (red only on fatal outcomes: no components ran or unreadable TEST_OUTPUT; component failures, including all failed, keep the PipelineRun green)                                                                                                                                                                                                                                                      |
| [`tekton/tasks/task-install-operator.yaml`](tekton/tasks/task-install-operator.yaml)                                                                                 | Reusable Tekton Task for OLM install + CSV verify (`install-rhoai`)                                                                                                                                                                                                                                                                                                                                                                                                                 |
| [`tekton/tasks/task-install-dep-operators.yaml`](tekton/tasks/task-install-dep-operators.yaml)                                                                       | Reusable Tekton Task: `setup-dependencies.sh`, RHCL CSV pin + `post-install-rhcl-operator.sh` on EPHC or external clusters (`install-dep-operators`; fails pipeline on error)                                                                                                                                                                                                                                                                                                       |
| [`install/rhcl_deps.py`](install/rhcl_deps.py)                                                                                                                       | RHCL CSV pin from rhoai-e2e manifest, `post-install-rhcl-operator.sh`, Authorino readiness (`ensure_maas_rhcl_dependency_stack`)                                                                                                                                                                                                                                                                                                                                                    |
| [`install/operator_install_scripts_checkout.py`](install/operator_install_scripts_checkout.py)                                                                       | Shared rhoai-e2e clone path resolution for install and component prep                                                                                                                                                                                                                                                                                                                                                                                                               |
| [`tekton/tasks/task-verify-operator-ready.yaml`](tekton/tasks/task-verify-operator-ready.yaml)                                                                       | Post-install dashboard readiness gate (Jenkins `verifyDashboardRoute`); stages `odh-dashboard-url.txt`                                                                                                                                                                                                                                                                                                                                                                              |
| [`runners/verify_operator_ready.py`](runners/verify_operator_ready.py)                                                                                               | Python entry for **`verify-operator-ready`** (dashboard wait + gateway curl)                                                                                                                                                                                                                                                                                                                                                                                                        |
| [`unit_tests/suite/test_pipeline_catalog_consistency.py`](unit_tests/suite/test_pipeline_catalog_consistency.py)                                                     | Drift test: validates every catalog component has a matching `test-*` pipeline task and `RUN_SMOKE_*` result                                                                                                                                                                                                                                                                                                                                                                        |
| [`config/rhoai-e2e-pipeline-snippets.yaml`](config/rhoai-e2e-pipeline-snippets.yaml)                                                                                 | Pattern reference for common step scripts (not a full pipeline mirror; see [Pipeline snippets](#pipeline-snippets-configrhoai-e2e-pipeline-snippetsyaml))                                                                                                                                                                                                                                                                                                                           |
| [`config/rhoai-e2e-tests-config.yaml`](config/rhoai-e2e-tests-config.yaml)                                                                                           | Declarative **phases** (ids, defaults, Tekton `RUN_*` mapping); read by `rhoai_e2e.py` and by `parse-pipeline-tests` after cloning `SCRIPTS_REPO`                                                                                                                                                                                                                                                                                                                                   |
| [`config/rhoai-e2e-components-smoke.yaml`](config/rhoai-e2e-components-smoke.yaml)                                                                                   | Per-component catalog (`smoke` + `tier1` markers in `qualityGatesMap.default`); used when component phases are in **`TEST_GATES`**                                                                                                                                                                                                                                                                                                                                                  |
| [`steps/tekton_util.py`](steps/tekton_util.py)                                                                                                                       | Shared library: `require_env`, `write_result`, `git_clone` (with optional RH internal TLS workaround), `run`, `parse_junit_summary`                                                                                                                                                                                                                                                                                                                                                 |
| [`steps/resolve_ocp_prefix.py`](steps/resolve_ocp_prefix.py)                                                                                                         | Tekton step: derive `OCP_VERSION_PREFIX` / default-minor prefix string for EPHC `pick-version`                                                                                                                                                                                                                                                                                                                                                                                      |
| [`steps/extract_fbcf_image.py`](steps/extract_fbcf_image.py)                                                                                                         | Tekton step: extract FBCF container image from a Konflux `ApplicationSnapshot` JSON                                                                                                                                                                                                                                                                                                                                                                                                 |
| [`steps/resolve_opendatahub_tests_image.py`](steps/resolve_opendatahub_tests_image.py)                                                                               | Tekton step: maps installed CSV version to `opendatahub-tests` image tag (`skopeo` probe, `:latest` fallback)                                                                                                                                                                                                                                                                                                                                                                       |
| [`runners/run_bvt_pytest.py`](runners/run_bvt_pytest.py)                                                                                                             | BVT pytest runner: single marker via env, or `BVT_SUITE=health` for cluster + operator                                                                                                                                                                                                                                                                                                                                                                                              |
| [`steps/summarize_test_output.py`](steps/summarize_test_output.py)                                                                                                   | Tekton step: parse JUnit XML files and write a Konflux-standardised `TEST_OUTPUT` result                                                                                                                                                                                                                                                                                                                                                                                            |
| [`steps/collect_diagnostics.py`](steps/collect_diagnostics.py)                                                                                                       | Tekton step: RHOAI triage + DSC/DSCi; OLM dumps when install ran; optional `oc adm inspect` on install or pipeline failure                                                                                                                                                                                                                                                                                                                                                          |
| [`steps/rhoai_triage.py`](steps/rhoai_triage.py)                                                                                                                     | Status report, events, operator highlights, since-window pod logs, issues summary                                                                                                                                                                                                                                                                                                                                                                                                   |
| [`runners/report/send_notification.py`](runners/report/send_notification.py)                                                                                         | Tekton step: Slack notification summarising pipeline run results                                                                                                                                                                                                                                                                                                                                                                                                                    |
| [`install/patch_cluster_pull_secret.py`](install/patch_cluster_pull_secret.py)                                                                                       | Tekton step: injects `quay.io/rhoai` credentials into the [EPHC](../../doc/contributing-konflux-testing-rhoai.md#ephc) cluster at all required levels                                                                                                                                                                                                                                                                                                                               |
| [`tekton/its/`](tekton/its/)                                                                                                                                         | In-tree [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) manifests (`e2e-*`) for `rhoai-tenant` FBC applications                                                                                                                                                                                                                                                                                                                                                          |
| [`tekton/its/its-e2e-ephc-ocp420-wb-mr-msrv-mrt-maas.yaml`](tekton/its/its-e2e-ephc-ocp420-wb-mr-msrv-mrt-maas.yaml)                                                 | [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) `e2e-ephc-ocp420-wb-mr-msrv-mrt-maas` - EPHC **slice A** on **`rhoai-fbc-fragment-ocp-420`** (in-tree; enable after upstream merge)                                                                                                                                                                                                                                                                                      |
| [`tekton/its/its-e2e-ephc-ocp421-dcy-plat.yaml`](tekton/its/its-e2e-ephc-ocp421-dcy-plat.yaml)                                                                       | [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) `e2e-ephc-ocp421-dcy-plat` - EPHC **slice B** on **`rhoai-fbc-fragment-ocp-421`** (`dashboard_cypress` + `platform`; enable after upstream merge)                                                                                                                                                                                                                                                                        |
| [`tekton/its/its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml`](tekton/its/its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml) | EPHC [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) on **`rhoai-fbc-fragment-ocp-422`** (mlops+tail slice; `optional: true`)                                                                                                                                                                                                                                                                                                                                            |
| [`tekton/its/its-e2e-ephc-ocp50-msrv-mrt-aip-ais.yaml`](tekton/its/its-e2e-ephc-ocp50-msrv-mrt-aip-ais.yaml)                                                         | EPHC [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) `e2e-ephc-ocp50-msrv-mrt-aip-ais` - OCP **5.0** slice on **`rhoai-fbc-fragment-ocp-50`** (`model_server`, `model_runtime`, `ai_pipelines`, `ai_safety_lmeval`)                                                                                                                                                                                                                                                     |
| [`suite/its_registry.py`](suite/its_registry.py)                                                                                                                     | Resolve in-tree ITS YAML by `metadata.name` for `--enable-its` / `--disable-its`                                                                                                                                                                                                                                                                                                                                                                                                    |
| [`suite/tests_plan.py`](suite/tests_plan.py)                                                                                                                         | Validates/normalizes `TESTS` strings using [`config/rhoai-e2e-tests-config.yaml`](config/rhoai-e2e-tests-config.yaml) (or `--tests-config`)                                                                                                                                                                                                                                                                                                                                         |
| [`install/install_and_verify.py`](install/install_and_verify.py)                                                                                                     | Tekton step: creates [OLM](../../doc/contributing-konflux-testing-rhoai.md#olm) resources, waits for [CSV](../../doc/contributing-konflux-testing-rhoai.md#csv) `Succeeded`, writes `INSTALL_STATUS`                                                                                                                                                                                                                                                                                |
| [`rhoai_e2e.py`](rhoai_e2e.py)                                                                                                                                       | Local CLI — apply/patch ITS for triggers, **`--enable-its`** / **`--disable-its`** for in-tree manifests, create a [PipelineRun](../../doc/contributing-konflux-testing-rhoai.md#pipelinerun), stream logs. Default **test-only (omit `--product`)** injects **test-only `PRODUCT` (empty)** (skips EPHC/install); use **`--install-dependencies`** with external kubeconfig for cluster prep. **`--product rhoai`** runs full install. **`TESTS`** is independent of product mode. |
| [`requirements.txt`](requirements.txt)                                                                                                                               | Python deps for unit tests (`pytest`, `pyyaml`, …); install via `make deps` or `pip install -r`                                                                                                                                                                                                                                                                                                                                                                                     |
| [`Makefile`](Makefile)                                                                                                                                               | `make test`, `make test-cli`, `make deps` (local unit tests, no `oc`)                                                                                                                                                                                                                                                                                                                                                                                                               |
| [`config/test-snapshot.yaml`](config/test-snapshot.yaml)                                                                                                             | Example [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot) for manual pipeline trigger                                                                                                                                                                                                                                                                                                                                                                            |
| [`config/test-pipelinerun.yaml`](config/test-pipelinerun.yaml)                                                                                                       | Example [PipelineRun](../../doc/contributing-konflux-testing-rhoai.md#pipelinerun) for local/manual execution                                                                                                                                                                                                                                                                                                                                                                       |

The canonical runnable pipeline is [`tekton/pipelines/rhoai-e2e-pipeline.yaml`](tekton/pipelines/rhoai-e2e-pipeline.yaml). Konflux Tekton does **not** support nested `pipelineRef` pipelines; reusable **tasks** live under [`tekton/tasks/`](tekton/tasks/).

### Pipeline snippets (`config/rhoai-e2e-pipeline-snippets.yaml`)

Konflux Tekton does **not** support nested `pipelineRef` pipelines. The runnable pipeline is [`tekton/pipelines/rhoai-e2e-pipeline.yaml`](tekton/pipelines/rhoai-e2e-pipeline.yaml); shared tasks are under [`tekton/tasks/`](tekton/tasks/) (BVT, component pytest, finalize, install-operator).

[`config/rhoai-e2e-pipeline-snippets.yaml`](config/rhoai-e2e-pipeline-snippets.yaml) documents **recurring step patterns** (clone scripts repo, `python -m steps.<module>` or `python -m runners.<module>`, kubeconfig staging). It is not a full extract of the pipeline. When you change task behavior, update the monolithic pipeline and any referenced `tekton/tasks/*.yaml` first; refresh snippets only when the pattern itself changes.

| Pattern                                                   | Purpose                                                                                                                                                                                           |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `clone-scripts-repo`                                      | Shallow git fetch of `SCRIPTS_REPO_*` into **`tests-shared/scripts-repo`** (once in **`parse-pipeline-tests`** only; downstream tasks mount the PVC)                                              |
| `run-rhoai-e2e-helper`                                    | `python -m steps.<module>` or `python -m runners.<module>` from `SCRIPTS_REPO_ROOT` (e.g. `runners.run_component_pytest`)                                                                         |
| `prepare-kubeconfig-ephc` / `prepare-kubeconfig-external` | Stage `/credentials/kubeconfig`                                                                                                                                                                   |
| `verify-operator-ready`                                   | Dashboard deployments + gateway HTTP preflight after install                                                                                                                                      |
| `pipeline-run-summary-step`                               | Dispatch `steps.pipeline_run_summary_steps`                                                                                                                                                       |
| `write-konflux-task-summary-finally`                      | Per-task `TASK_MESSAGE` via `tekton/scripts/run_write_task_message.sh` (standalone Tasks use `finally:`; inline pipeline `taskSpec`s use a last step - Konflux rejects nested `taskSpec.finally`) |

ITS objects under [`tekton/its/`](tekton/its/) colocate each IntegrationTestScenario with its PipelineRun shell in one YAML file (document 1 = shell for Integration Service; document 2 = ITS for `oc apply`), not pipeline snippets.

### Konflux UI (reading a PipelineRun)

The [Pipeline flow](#pipeline-flow) diagram is the expected DAG. In the UI:

- **Task runs** — each **`test-<component>`** is its own node; unselected catalog tasks stay grey/skipped when **`COMPONENTS`** is a subset. Inside a TaskRun, **`smoke`** and **`tier1`** (when both in `TEST_GATES`) share **one** pytest session (`-m 'smoke or tier1'`). **`bvt-health-checks`** has no `onError: continue` (failure blocks smoke). Each **`test-*`** uses **`onError: continue`**. **`test-finalize`** aggregates **`TEST_OUTPUT`**; **`publish-results`** uploads **`tests-payload/`**.
- **publish-results → Results** — `TEST_OUTPUT` / `ARTIFACTS_URL` / `RUN_SUMMARY` / `CLUSTER`. Step **`patch-summary-annotations`** prints the human-readable summary in the task log.
- **Triggering Snapshot** — the **`parse-pipeline-tests`** task prints **`Snapshot:`** (and **`Snapshot URL:`**) in its log and writes the **`TRIGGER_SNAPSHOT`** / **`TRIGGER`** pipeline-level Results rows (top of the Results panel). When the namespace, application, and Snapshot name are all known, the log prints a `Snapshot URL: <base-url>/ns/<ns>/applications/<app>/snapshots/<name>` template with a hint to replace `<base-url>` with the Konflux UI origin (task logs render plain text, so the path cannot be auto-linked). For Snapshot-triggered runs, clicking **Snapshot** on the PipelineRun Details tab opens the same page. A manual run whose inline `SNAPSHOT` has no `metadata.name`, such as `config/test-pipelinerun.yaml`, prints neither line. The **`rhoai-e2e.snapshot`** annotation and the publish-results summary block carry the Snapshot name regardless. On the skip path (below `MIN_RHOAI_VERSION` or conforma failure), the run ends with a yellow `TEST_OUTPUT: WARNING` (or fails at `check-requested-gates-ran`); no cluster is installed and no tests run.

## Tenant and application

[`tekton/its/`](tekton/its/) [`its-e2e-ephc-ocp420-wb-mr-msrv-mrt-maas.yaml`](tekton/its/its-e2e-ephc-ocp420-wb-mr-msrv-mrt-maas.yaml) targets **`rhoai-tenant`**, application **`rhoai-fbc-fragment-ocp-420`**, with EPHC **slice A** `COMPONENTS` (pairs with [`its-e2e-ephc-ocp421-dcy-plat.yaml`](tekton/its/its-e2e-ephc-ocp421-dcy-plat.yaml) = slice B on ocp-421). Keep both in-tree until after upstream merge; debug with `--run-its e2e-ephc-ocp420-wb-mr-msrv-mrt-maas` or `e2e-ephc-ocp421-dcy-plat` and `--konflux-app testops-playpen`. Re-applying the ocp-420 ITS on the FBC app cuts that app over from the previous full matrix to slice A.

**Why extra PipelineRuns appear:** A Konflux [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot) for an **Application** starts **one `PipelineRun` per `IntegrationTestScenario`** that matches that app. Old scenarios still **on the cluster** (for example `rhoai-test` → `testops-e2e-test`) are **not** removed when you update git; they keep firing until deleted. **`testops-playpen-enterprise-contract-*`** runs are **Enterprise Contract** policy checks - separate from rhoai-e2e; tune or disable them in Konflux application / release / EC settings for your tenant, not via `tekton/pipelines/rhoai-e2e-pipeline.yaml`.


> **PipelineRun naming:** Konflux-visible runs use the **`e2e-`** prefix (end-to-end tests). **`rhoai_e2e.py`** CLI-direct runs use `generateName` `e2e-cli-{user}-{cluster}-{ocp}-…` (e.g. `e2e-cli-nmanos-ephc-ocp50-rhoai-smoke-7kx2p`; a single `--components` id is appended after the gates). The **`ocp`** token is the OCP target from `--ocp-version` / `OCP_VERSION_PREFIX` compacted as `ocp{major}{minor}` (`5.0` → `ocp50`, `4.20` → `ocp420`) and is omitted when unknown or already present in an ITS profile (`e2e-its-ocp422-…`). Hyphen tokens that repeat the user, product, gates, or `e2e` are dropped from the cluster label and omitted from later segments when the cluster or ITS profile already carries the same word (e.g. `nmanos-konflux1` → `e2e-cli-nmanos-konflux1-…`, not `…-nmanos-nmanos-konflux1-…`). Integration Service runs use **document 1** in each [`tekton/its/its-*.yaml`](tekton/its/) file (PipelineRun shell first so the git resolver decodes a PipelineRun). `resolverRef.pathInRepo` points at that same file; `generateName` must match `PIPELINERUN_GENERATE_PREFIX` (Tekton cannot substitute params in `generateName`). `--enable-its` applies only **document 2** (IntegrationTestScenario). CLI `--run-its` builds the prefix dynamically via [`create_direct_pipelinerun`](runners/cli/runner_mixin_trigger.py). Production ITS names use `e2e-*` (for example `e2e-konflux-rhoai1-ocp50`); the pipeline and repo folder remain `rhoai-e2e` internally. Rerun a manual run via **`rhoai-e2e.trigger-command`** or repeat the same CLI flags.

**Quay pull auth (Vault default):** Install, structural FBC, and registry prep load `quay.io/rhoai`
credentials at runtime via mounted **`vault-approle`** → Vault KV **`apps/rhods-ci/aws/rosa-hcp`**
key **`rosahcp-quay-auth`** (same Jenkins source as ROSA HCP Kyverno). `QUAY_PULL_VAULT_KV_PATH` /
`QUAY_PULL_VAULT_KEYS` override that KV path and key list; both are read inside
[`k8s/vault_runtime.py`](k8s/vault_runtime.py) only, so set them on the task step's environment
(in the ITS/task YAML) - they are not pipeline parameters. With **`SECRET_SOURCE=tenant`** or
**`QUAY_PULL_SECRET_SOURCE=tenant`**, the mounted secret wins first. Otherwise a stale
**`rhoai-external-quay-secret`** is only a fallback when Vault is unreachable or reachable but
yields no usable `auths` for the configured keys and no Kyverno mount applies.

`SECRET_SOURCE` **is** a pipeline parameter (default `vault`) and every task that resolves quay
credentials receives it, including [`prepare-cluster-registry`](tekton/tasks/task-prepare-cluster-registry.yaml)
via [`rhoai-e2e-pipeline.yaml`](tekton/pipelines/rhoai-e2e-pipeline.yaml). Setting it once on the
PipelineRun selects the backend for the whole run; `QUAY_PULL_SECRET_SOURCE` still overrides it
per step and takes precedence.

The full pull-secret setup (global pull secret merge, `additional-pull-secret`, ROSA HCP Kyverno) is
gated on **resolved credentials**, not on the mount file existing: Vault-only runs still get the same
prep. Rosa HCP also reads the Vault-staged **`.dockerconfigjson`** from the Kyverno stage dir before
raising.

Tenant mount secrets rotate on their own schedule, so the fallback stays off unless you opt in with
**`QUAY_PULL_ALLOW_TENANT_FALLBACK=1`**; each ITS still sets **`QUAY_PULL_SECRET_NAME`**
(e.g. `rhoai-external-quay-secret`) to provide that mount. `QUAY_PULL_ALLOW_TENANT_FALLBACK` is not
a pipeline parameter: add it to the step `env:` of the tasks that need it in the ITS/task YAML - for
registry prep that is the `prepare-cluster-registry` step in
[`task-prepare-cluster-registry.yaml`](tekton/tasks/task-prepare-cluster-registry.yaml). Leave it
unset to keep Vault-only behaviour.

Channel defaults:

- `python3 …/rhoai_e2e.py --product rhoai --rhoai-version <x.y>` auto-selects `stable` (2.x), `stable-<x.y>` (3.x+ GA), or `beta` (EA / no version); use `--rhoai-channel stable-3.x` for the rolling 3.x GA channel

## Auth strategy for IDMS mirrors

The [RHOAI](../../doc/contributing-konflux-testing-rhoai.md#rhoai) operator bundle images are referenced in the [FBC](../../doc/contributing-konflux-testing-rhoai.md#fbc--fbcf) as `registry.redhat.io/rhoai/odh-operator-bundle@sha256:...` but are only accessible at `quay.io/rhoai/`. The pipeline configures an [IDMS](../../doc/contributing-konflux-testing-rhoai.md#idms) mirror at cluster provisioning to redirect `registry.redhat.io/rhoai` → `quay.io/rhoai`.

However, [OLM's](../../doc/contributing-konflux-testing-rhoai.md#olm) bundle-unpack job runs on a worker node via [CRI-O](../../doc/contributing-konflux-testing-rhoai.md#cri-o), and [CRI-O](../../doc/contributing-konflux-testing-rhoai.md#cri-o) < 1.34 (OCP ≤ 4.20) has a known bug ([cri-o/cri-o#4941](https://github.com/cri-o/cri-o/issues/4941)): **pod-level `imagePullSecrets` are not forwarded to [IDMS](../../doc/contributing-konflux-testing-rhoai.md#idms) mirror registry pulls**. OpenShift documentation explicitly states that for [IDMS](../../doc/contributing-konflux-testing-rhoai.md#idms) mirror registries, only the cluster-wide global pull secret is supported - not project or pod pull secrets.

In a standard cluster, updating the global pull secret propagates via the Machine Config Operator ([MCO](../../doc/contributing-konflux-testing-rhoai.md#mco)). In [HyperShift](../../doc/contributing-konflux-testing-rhoai.md#hypershift), [MCO](../../doc/contributing-konflux-testing-rhoai.md#mco) changes trigger **node replacement** (not in-place update), which takes 15-30 minutes - too slow for an ephemeral integration test.

**Solution:** `patch_cluster_pull_secret.py` creates a secret named `additional-pull-secret` in `kube-system`. [HyperShift's](../../doc/contributing-konflux-testing-rhoai.md#hypershift) **Hosted Cluster Config Operator ([HCCO](../../doc/contributing-konflux-testing-rhoai.md#hcco))** automatically detects this secret and deploys a `global-pull-secret-syncer` DaemonSet in `kube-system` that:

- Merges credentials into `/var/lib/kubelet/config.json` on each node
- Restarts kubelet via systemd [DBus](../../doc/contributing-konflux-testing-rhoai.md#dbus)

This is the **official [HyperShift](../../doc/contributing-konflux-testing-rhoai.md#hypershift) mechanism** for propagating pull-secret changes without node replacement. `install_and_verify.py` waits for the syncer to complete on all nodes before creating the Subscription.

> **Note:** Use namespace-specific credential keys (e.g. `quay.io/rhoai`) rather than bare `quay.io` in `additional-pull-secret`. [HCCO](../../doc/contributing-konflux-testing-rhoai.md#hcco) applies original-pull-secret entries with higher precedence on conflict, so namespace-specific keys avoid being overridden.

## Triggering

- **Automatic (Konflux CI):** New [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot) → matching [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) → [PipelineRun](../../doc/contributing-konflux-testing-rhoai.md#pipelinerun). Example ITS: [`tekton/its/`](tekton/its/), [`its-e2e-ephc-ocp421-dcy-plat.yaml`](tekton/its/its-e2e-ephc-ocp421-dcy-plat.yaml), [`its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml`](tekton/its/its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml).
- **Manual (CLI):** [`rhoai_e2e.py`](rhoai_e2e.py) applies or overrides the sandbox [ITS](../../doc/contributing-konflux-testing-rhoai.md#its), resolves an image when needed, creates a [PipelineRun](../../doc/contributing-konflux-testing-rhoai.md#pipelinerun) directly (or via Snapshot when using raw `oc create -f`), and streams logs.
- **Manual (`oc` only):** After [logging in](../../doc/contributing-konflux-testing-rhoai.md#log-in-and-pick-a-namespace) to the tenant namespace, apply an [ITS](../../doc/contributing-konflux-testing-rhoai.md#its), then create a [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot) (pinned file or latest image for your app label). Example for the [RHOAI](../../doc/contributing-konflux-testing-rhoai.md#rhoai) sandbox [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) and `rhoai-fbc-fragment-ocp-421`:

```bash
# Prefer playpen debug until after upstream merge; applying ocp421 on FBC cuts over to slice A:
# oc apply -n rhoai-tenant -f integration-tests/rhoai-e2e/tekton/its/its-e2e-ephc-ocp421-dcy-plat.yaml
oc create -n rhoai-tenant -f integration-tests/rhoai-e2e/config/test-snapshot.yaml
# Or substitute the latest snapshot image (adjust -l / jsonpath for your application):
LATEST=$(oc get snapshots -n rhoai-tenant \
  --sort-by=.metadata.creationTimestamp \
  -l appstudio.openshift.io/application=rhoai-fbc-fragment-ocp-421 \
  -o jsonpath='{.items[-1].spec.components[0].containerImage}')
sed "s|containerImage:.*|containerImage: $LATEST|" \
  integration-tests/rhoai-e2e/config/test-snapshot.yaml | oc create -n rhoai-tenant -f -
oc get pipelinerun -n rhoai-tenant
python3 integration-tests/rhoai-e2e/rhoai_e2e.py -w --konflux-namespace rhoai-tenant --konflux-app testops-playpen
```

For generic Konflux testing (login, namespaces, [PipelineRun](../../doc/contributing-konflux-testing-rhoai.md#pipelinerun) vs [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot)/[ITS](../../doc/contributing-konflux-testing-rhoai.md#its); [manual vs ITS vs PAC](../../doc/contributing-konflux-testing-rhoai.md#how-integration-runs-are-triggered)), see [contributing guide](../../doc/contributing-konflux-testing-rhoai.md#terms-and-abbreviations).

### IntegrationTestScenario admin (`--enable-its` / `--disable-its` / `--run-its`)

#### Conforma before e2e (Integration Service)

Integration Service may start conforma and rhoai-e2e **PipelineRuns on the same Snapshot in parallel**. In-pipeline **`wait-for-conforma`** polls for up to **`CONFORMA_GATE_TIMEOUT_SEC`** (default 1800s) and can time out after conforma already succeeded.

Completed conforma PipelineRuns can also be **deleted by Pipeline-as-Code `max-keep-runs`** minutes after they finish, before the e2e gate starts polling. `wait-for-conforma` therefore falls back to the Snapshot annotation **`test.appstudio.openshift.io/status`** (per-scenario terminal result written by Integration Service, which outlives the PipelineRun) whenever the live PipelineRun list has no conforma run for the Snapshot. Conforma PipelineRun evidence wins when both are available; a terminal `TestFail` there is still a gate skip.

In-tree EPHC [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) listen on **`component_rhoai-fbc-fragment-ocp-{420,421,422,50}`** and keep the pipeline default **`WAIT_FOR_CONFORMA=true`**. Conforma selects the same component contexts, so both sides of each tenant **`ComponentGroup.testGraph`** edge match the **same build Snapshot**. **`MIN_RHOAI_VERSION`** (default `3.5`) still skips e2e when the snapshot catalog line is below that floor. Tenant operators must wire [Konflux test order](https://konflux-ci.dev/docs/testing/integration/order/) with **`failFast: true`** on the conforma prerequisite so e2e ITS PLRs are **not created until conforma passes**. Confirm conforma **`metadata.name`** on the cluster before applying a graph; conforma definitions live in releng / tenant CRs, not in this repo.

| FBC application              | Conforma ITS (prerequisite)       | rhoai-e2e ITS (dependent)                                                                  |
| ---------------------------- | --------------------------------- | ------------------------------------------------------------------------------------------ |
| `rhoai-fbc-fragment-ocp-420` | `conforma-fbc-rhoai-prod-ocp-420` | `e2e-ephc-ocp420-wb-mr-msrv-mrt-maas`                                                      |
| `rhoai-fbc-fragment-ocp-421` | `conforma-fbc-rhoai-prod-ocp-421` | `e2e-ephc-ocp421-dcy-plat`                                                                 |
| `rhoai-fbc-fragment-ocp-422` | `conforma-fbc-rhoai-prod-ocp-422` | `e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi` |
| `rhoai-fbc-fragment-ocp-50`  | `conforma-fbc-rhoai-prod-ocp-50`  | `e2e-ephc-ocp50-msrv-mrt-aip-ais`, `e2e-konflux-rhoai1-ocp50`                                       |

After changing **`WAIT_FOR_CONFORMA`** or **`spec.contexts`** in `tekton/its/`, re-run **`--enable-its`** for each profile on the FBC apps.

**ITS cadence (Track A + B):** EPHC 420/421/422/50 trigger on FBC **component builds** (`component_*` Snapshots), gated by conforma through **`ComponentGroup.testGraph`**. `e2e-konflux-rhoai1-ocp50` stays on **`override`**. When you need digest dedupe or an explicit re-trigger, create a gated sync Snapshot in the matching context:

```bash
# Track A — EPHC 420/421/422, up to 3 e2e PLRs when digests changed (every few days)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --sync-fbc-e2e-snapshots \
  --sync-fbc-context component --konflux-namespace rhoai-tenant

# Track B — EPHC 422 only, component context
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --sync-fbc-e2e-snapshots \
  --sync-fbc-slices 422 --sync-fbc-context component --konflux-namespace rhoai-tenant
```

`--sync-fbc-context component` omits the override type label, so Integration Service derives `component_<fbc_component>` from `spec.components` and triggers the in-tree EPHC ITS. The default (`override`) covers `e2e-konflux-rhoai1-ocp50` only:

```bash
# K-R1 promotion-style ~1–2/day on ocp-50 (override context)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --sync-fbc-e2e-snapshots \
  --sync-fbc-slices 50 --konflux-namespace rhoai-tenant
```

Do not add `override` to a `component_*` ITS: conforma would not match the override Snapshot, leaving the testGraph edge without a prerequisite. A plain FBC component build is already an equivalent gated trigger (no digest change, no build, no Snapshot, no e2e), so cron sync is optional for EPHC; use `--run-its` for one-shot verification. Digest state: **`~/.cache/rhoai-e2e/rh-nightly-last-triggered.json`**, keyed per namespace and context (`override` and `component` track digests independently). Pass **`--force-sync-fbc`** or **`--sync-fbc-dry-run`** to override or preview. Sync persists state **after each** successful Snapshot; resolver errors exit **non-zero** (digest-only skips still exit 0).

**Rollout (RHAI-21827):** `component_*` contexts plus default **`WAIT_FOR_CONFORMA=true`** only gate e2e once **tenant testGraph** orders conforma → e2e on the same Snapshot with **`failFast: true`** on the conforma prerequisite (Konflux default is `false`). Track B promotion Snapshots / ReleasePlan selection is **not** implemented here — sync mirrors the latest fragment-app image only. Schedule cadence and capture budget evidence are operator-owned.

Rh-nightly stays on **FBC ocp-50** (full matrix, external cluster). EPHC smoke is split across FBC apps: **ocp-420 = slice A** (all smoke except Cypress/platform), **ocp-421 = slice B** (`dashboard_cypress` + `platform` only), **ocp-50 = OCP 5.0 core** (`model_server`, `model_runtime`, `ai_pipelines`, `ai_safety_lmeval`). Debug on **`testops-playpen`** with `--run-its e2e-ephc-ocp420-wb-mr-msrv-mrt-maas` or `e2e-ephc-ocp421-dcy-plat` plus **`--konflux-app testops-playpen`** (use a fork branch with **`--konflux-repo`/`--konflux-branch`** to test unmerged code; `--run-its` reads the in-tree ITS manifest). Do **not** `--enable-its` for the ocp-420 / ocp-421 ITS on FBC apps until after this PR merges upstream; re-applying the ocp-420 ITS cuts that app over from full matrix to slice A.

| ITS name                                                      | Konflux Application              | Cluster                      | `CLUSTER_SOURCE`              | Auto-trigger context                    | Smoke          | ITS PipelineRun prefix                                             |
| ------------------------------------------------------------- | -------------------------------- | ---------------------------- | ----------------------------- | --------------------------------------- | -------------- | ------------------------------------------------------------------ |
| `e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi` | **`rhoai-fbc-fragment-ocp-422`** | EPHC (ephemeral)             | `EPHC`                        | `component_rhoai-fbc-fragment-ocp-422`  | **mlops+tail** | `e2e-its-e2e-ephc-ocp422-aip-ray-…-` (trimmed to DNS 63 if needed) |
| `e2e-konflux-rhoai1-ocp50`                                      | **`rhoai-fbc-fragment-ocp-50`**  | konflux-rhoai1 (external S3) | `rhoai-e2e-s3-konflux-rhoai1` | `override` (`--sync-fbc-slices 50`)     | full matrix    | `e2e-its-e2e-konflux-rhoai1-ocp50-*` (10h timeout)                  |
| `e2e-ephc-ocp420-wb-mr-msrv-mrt-maas`                         | **`rhoai-fbc-fragment-ocp-420`** | EPHC (ephemeral)             | `EPHC`                        | `component_rhoai-fbc-fragment-ocp-420`  | **slice A**    | `e2e-its-e2e-ephc-ocp420-wb-mr-msrv-mrt-maas-*`                    |
| `e2e-ephc-ocp421-dcy-plat`                                    | **`rhoai-fbc-fragment-ocp-421`** | EPHC (ephemeral)             | `EPHC`                        | `component_rhoai-fbc-fragment-ocp-421`  | **slice B**    | `e2e-its-e2e-ephc-ocp421-dcy-plat-*`                               |
| `e2e-ephc-ocp50-msrv-mrt-aip-ais`                             | **`rhoai-fbc-fragment-ocp-50`**  | EPHC (ephemeral)             | `EPHC`                        | `component_rhoai-fbc-fragment-ocp-50`   | OCP 5.0 core   | `e2e-its-e2e-ephc-ocp50-msrv-mrt-aip-ais-*`                        |

Use [`rhoai_e2e.py`](rhoai_e2e.py) to apply or remove in-tree [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) manifests by **`metadata.name`**, **rhoai-e2e-relative path** (preferred, e.g. `tekton/its/its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml`), **repo-relative path** (e.g. `integration-tests/rhoai-e2e/tekton/its/…`), or **absolute path** under the repository root. **`--enable-its`** applies the ITS only (launch-and-forget); only Konflux rollout flags are allowed (`--konflux-repo`, `--konflux-branch`, `--konflux-app`). **`--run-its`** creates a one-shot direct CLI PipelineRun (`e2e-cli-*`, Konflux **Incoming**) without applying ITS; cluster and test overrides (`--components`, `--tests`, `--external-kubeconfig`, etc.) are allowed.

**Debug on playpen:** pass **`--konflux-app testops-playpen`** on `--enable-its` or `--run-its` to patch `spec.application` at apply time (does not auto-trigger on upstream FBC builds — playpen Snapshots only). Pass **`--external-kubeconfig PATH`** on **`--run-its`** to run on a pooled cluster instead of `rhoai-e2e-kubeconfig-rh-nightly-pm`. Omit both flags to use manifest defaults (`rhoai-fbc-fragment-ocp-422` + rh-nightly-pm secret for rh-nightly).

**Steady state — EPHC 420/421/422:** after **`--enable-its`**, each FBC **component build** produces a `component_*` Snapshot and starts e2e once conforma passes (tenant **testGraph**, **`failFast: true`**). No `override` context and no cron sync are required; for a manual re-trigger without a new build, run **`--sync-fbc-e2e-snapshots --sync-fbc-context component --sync-fbc-slices <NNN>`** or use **`--run-its`**.

**Steady state — konflux-rhoai1 (ocp-50 FBC app):** **`--enable-its` alone does not start e2e** — this ITS listens on context **`override`**, so e2e PLRs run only after cron or manual **`--sync-fbc-e2e-snapshots --sync-fbc-slices 50`** creates override Snapshots. Apply from **`main`** after merge.

```bash
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --enable-its e2e-konflux-rhoai1-ocp50 \
  --konflux-repo https://github.com/opendatahub-io/odh-konflux-central.git \
  --konflux-branch main \
  --konflux-namespace rhoai-tenant
```

**After this PR merges upstream** (EPHC slice A on 420 + slice B on 421). Reapplying switches these ITS to `component_*`, so retire any `override`-context cron for 420/421 or switch it to `--sync-fbc-context component`; the next FBC component build then triggers e2e after conforma passes:

```bash
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --enable-its e2e-ephc-ocp420-wb-mr-msrv-mrt-maas \
  --konflux-repo https://github.com/<you>/odh-konflux-central.git \
  --konflux-branch main \
  --konflux-namespace rhoai-tenant
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --enable-its e2e-ephc-ocp421-dcy-plat \
  --konflux-repo https://github.com/<you>/odh-konflux-central.git \
  --konflux-branch main \
  --konflux-namespace rhoai-tenant
```

Tenant secret **`rhoai-e2e-kubeconfig-rh-nightly-pm`** must exist before rh-nightly runs. All three ITS use `optional: true` so failures do not block FBC release.

**Autonomous external login (default):** **`refresh-external-kubeconfig`** (in **`external-cluster-ready`**) loads **`rosa-admin`** from **`s3://hcp-clusters-mdata/openshift-cli-installer/<cluster>.zip`** using Vault **`apps/rhods-ci/openshift`** / **`rosaCcsAdmin`** AWS keys (mounted **`vault-approle`**), then **`oc login`**. Refreshed kubeconfig is written back to **`CLUSTER_SOURCE`** when that tenant Secret exists. Legacy Konflux htpasswd Secrets (**`rhoai-e2e-external-*-credentials`**) apply only with **`EXTERNAL_LOGIN_SOURCE=tenant`** or an explicit **`EXTERNAL_CREDENTIALS_SECRET`** override after S3 fails.

**Shared external cluster:** unlike EPHC (one cluster per run), each physical external cluster allows only **one active rhoai-e2e PipelineRun** at a time. **`external-cluster-ready`** writes **`OPENSHIFT_VERSION`** / **`ocpMinor`** from live **`clusterversion`**; **`publish-results`** repeats **`OPENSHIFT_VERSION`** for the run summary (catalog **`OCP_VERSION`** on the PipelineRun stays informational). Matching uses **`rhoai-e2e.cluster-key`** (normalized API server hostname from the kubeconfig, e.g. `api.ods-qe-psi-23.osp.rh-ods.com`) with fallbacks to **`rhoai-e2e.cluster`** / **`CLUSTER_SOURCE`**. No OpenShift cluster UUID is queried. The CLI creates the PipelineRun immediately (after a fast Konflux lock-query check) and **`external-cluster-ready`** polls in **`assert-external-cluster-idle`** until the cluster is idle (covers CLI, Integration Service, and PAC auto-triggers). Pass **`--force-cluster-run`** to skip that wait and allow parallel runs on the same cluster. EPHC is never serialized. For ROSA HCP hibernation around the run see [ROSA HCP lifecycle](#rosa-hcp-lifecycle) (start is automatic; **`--stop-cluster-post-build`** is opt-in).

| Goal                                                   | Command                                                                                                                |
| ------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------- |
| Enable EPHC 422 ITS (FBC app, auto on upstream builds) | `--enable-its e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi`                                             |
| Debug EPHC 422 ITS on playpen (manual Snapshots only)  | `--enable-its e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi --konflux-app testops-playpen`               |
| Debug rh-nightly ITS cluster on playpen                | add `--external-kubeconfig ~/.kube/<cluster>` to **`--run-its`**                                                       |
| Enable EPHC slice A (420 FBC) after upstream merge     | `--enable-its e2e-ephc-ocp420-wb-mr-msrv-mrt-maas`                                                                     |
| Enable EPHC slice B (421 FBC) after upstream merge     | `--enable-its e2e-ephc-ocp421-dcy-plat`                                                                                |
| Debug EPHC ITS on playpen (manual Snapshots only)      | `--enable-its e2e-ephc-ocp420-wb-mr-msrv-mrt-maas --konflux-app testops-playpen` (slice B: `e2e-ephc-ocp421-dcy-plat`) |
| Run EPHC slice now on playpen                          | `--run-its e2e-ephc-ocp420-wb-mr-msrv-mrt-maas --konflux-app testops-playpen` (slice B: `e2e-ephc-ocp421-dcy-plat`)    |
| Run EPHC 422 now (direct CLI PR, streams logs)         | `--run-its e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi`                                                |
| Scoped smoke debug                                     | `--run-its e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi --tests smoke --components dashboard_cypress`   |
| Disable a profile                                      | `--disable-its NAME`                                                                                                   |

**How to tell how a PipelineRun was started** (Konflux Activity **Trigger** is always **Push** for Snapshot-driven runs — use name + annotations instead):

| Path                                                      | PipelineRun name prefix                                                                                                               | Konflux **Trigger** | `rhoai-e2e.trigger-type` |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ------------------- | ------------------------ |
| **CLI direct** (`--run-its`, default trigger without ITS) | `e2e-cli-<user>-*`                                                                                                                    | **Incoming**        | `manual`                 |
| **Integration Service** (upstream FBC build Snapshot)     | `e2e-its-<metadata.name>-*` (see `integration_test_scenario_generate_prefix()`; tail ITS may drop trailing `-segments` to fit DNS 63) | **Push**            | _(absent)_               |

**`parse-pipeline-tests`** step **`print-run-context`** logs trigger/FBC details and writes **separate Results rows** (`TRIGGER`, `KONFLUX_EVENT`, `FBC`, `CLUSTER`, `RUN`, `TRIGGER_CMD`, …). **`rhoai_e2e.py -w PIPELINERUN`** prints **Trigger context** (annotations) at the end of the watch summary.

**Example Results (upstream FBC build — Integration Service):**

| Result          | Value                                                       |
| --------------- | ----------------------------------------------------------- |
| `TRIGGER`       | Integration Service (upstream FBC build)                    |
| `KONFLUX_EVENT` | Push — Integration Service (Snapshot / ITS)                 |
| `SNAPSHOT`      | rhoai-fbc-fragment-ocp-422-on-push-xyz                      |
| `FBC`           | rhoai-fbc-fragment-ocp-422 @ sha256:ab0042e79c99…           |
| `CLUSTER`       | rh-nightly-pm                                               |
| `RUN`           | product=rhoai, tests=bvt,smoke                              |
| `TRIGGER_CMD`   | (none — upstream component build; Integration Service only) |

**Example Results (CLI direct `--run-its`):**

| Result          | Value                                                          |
| --------------- | -------------------------------------------------------------- |
| `TRIGGER`       | CLI direct (manual trigger)                                    |
| `KONFLUX_EVENT` | Incoming — CLI direct PipelineRun                              |
| `FBC`           | rhoai-fbc-fragment-ocp-422 @ sha256:d9f54f26a526…              |
| `CLUSTER`       | rh-nightly-pm                                                  |
| `RUN`           | product=rhoai, tests=bvt,smoke                                 |
| `TRIGGER_CMD`   | python3 integration-tests/rhoai-e2e/rhoai_e2e.py … --run-its … |

**`--run-its`** creates a **direct PipelineRun** using params from the ITS manifest (`e2e-cli-{user}-…` prefix; Konflux **Trigger: Incoming**). It resolves the **latest snapshot on the ITS `spec.application`** for `RHOAI_FBC_NAME` (one Konflux Application, not `rhoai-v*` fan-out; offline YAML is fallback only). After trigger it **waits and streams logs** like a normal CLI run. It does **not** apply the ITS to the cluster or use Integration Service. Steady `--enable-its` uses Integration Service; each ITS `pathInRepo` points at the same colocated [`tekton/its/its-*.yaml`](tekton/its/) file (document 1) with per-ITS `PIPELINE_TIMEOUT` and `PIPELINERUN_GENERATE_PREFIX`.

```bash
# One-shot verify via direct CLI PipelineRun (fork branch until merged to main)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --run-its e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi \
  --konflux-namespace rhoai-tenant --konflux-app testops-playpen \
  --konflux-repo https://github.com/<you>/odh-konflux-central.git \
  --konflux-branch olminstall_smoke
```

Tooling for local debug commands in this section:

- `oc` (required)
- `python3` (required for [`rhoai_e2e.py`](rhoai_e2e.py); use **`-w`** to stream logs or replay from KubeArchive)
- `tkn` (optional; trigger mode uses it when installed, otherwise polls with `oc`)
- `yq` (required for `rhoai_e2e.py` trigger/apply: the CLI always patches ITS param **`PRODUCT`** to match **`--product`**, plus any of `--konflux-repo`, `--konflux-branch`, `--rhoai-channel`, `--ocp-version`, `--ocp-channel`, non-default **`--tests`**, or **`--slack-channel-id`**)

Quick watch after triggering (newest rhoai-e2e run for the app; add a PipelineRun name after `-w` to target one run):

```bash
python3 integration-tests/rhoai-e2e/rhoai_e2e.py -w --konflux-namespace rhoai-tenant --konflux-app testops-playpen
```

## Parameters (Pipeline)

| Parameter                         | Default                                                                                                                                                                                                                  | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `RHOAI_FBC_NAME`                  | `odh-operator-catalog`                                                                                                                                                                                                   | [Snapshot](../../doc/contributing-konflux-testing-rhoai.md#snapshot) component name for the catalog fragment. **`rhoai_e2e.py`** sets **`rhoai-fbc-fragment-ocp-4XX`** when **`--product rhoai`** resolves by OCP minor (for example **`rhoai-fbc-fragment-ocp-421`** for **`4.21`**). Used by **`extract-fbcf-image`** to locate the image inside **`SNAPSHOT`**.                                                                                                                                                               |
| `RHOAI_FBC_IMAGE`                 | _(rhoai_e2e sets on trigger)_                                                                                                                                                                                            | Informational FBC catalog pullspec for Konflux UI. Empty / **`unspecified (default)`** with **test-only `PRODUCT` (empty)**. Resolved pullspec (or exact ref with **`--image`**) for **`--product rhoai`**. Install uses pipeline result **`FBCF_IMAGE`** (**`n/a`** when test-only).                                                                                                                                                                                                                                            |
| `OPERATOR_NAMESPACE`              | `redhat-ods-operator`                                                                                                                                                                                                    | Namespace for operator installation (must match [OLM](../../doc/contributing-konflux-testing-rhoai.md#olm) package expectations; `install_and_verify.py` adapts rhoai-e2e manifests to this namespace)                                                                                                                                                                                                                                                                                                                           |
| `OPERATOR_NAME`                   | `rhods-operator`                                                                                                                                                                                                         | [OLM](../../doc/contributing-konflux-testing-rhoai.md#olm) package via upstream olminstall `install-operator.sh`. [RHOAI](../../doc/contributing-konflux-testing-rhoai.md#rhoai) Konflux catalog uses **`rhods-operator`** (Jenkins `odhTestConfigOperator` parity).                                                                                                                                                                                                                                                             |
| `HYPERSHIFT_INSTANCE_TYPE`        | `m5.2xlarge`                                                                                                                                                                                                             | AWS worker instance type for the ephemeral [HyperShift](../../doc/contributing-konflux-testing-rhoai.md#hypershift) cluster                                                                                                                                                                                                                                                                                                                                                                                                      |
| `SCRIPTS_REPO_URL`                | `https://github.com/opendatahub-io/odh-konflux-central.git`                                                                                                                                                              | Repo that provides `integration-tests/rhoai-e2e/` (`install/`, `steps/`, `runners/`, …)                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `SCRIPTS_REPO_REVISION`           | `main`                                                                                                                                                                                                                   | Branch/SHA of the scripts repo                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `OLMINSTALL_REPO_URL`             | `https://gitlab.cee.redhat.com/data-hub/olminstall.git`                                                                                                                                                                  | Upstream olminstall repo with tested OLM manifests (`resources/install-rhods-operator.yaml`, `resources/install-rhcl-operator.yaml`) and `utils/` helpers                                                                                                                                                                                                                                                                                                                                                                        |
| `OLMINSTALL_REPO_REVISION`        | `main`                                                                                                                                                                                                                   | Branch/SHA of the upstream olminstall repo                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `OLMINSTALL_GITOPS_BRANCH`        | _(empty)_                                                                                                                                                                                                                | odh-gitops branch for `setup-dependencies.sh -b` (Jenkins **`GITOPS_REPO_BRANCH`** parity; empty = rhoai-e2e default `main`)                                                                                                                                                                                                                                                                                                                                                                                                     |
| `SETUP_DEPENDENCIES_ARGS`         | `-M`                                                                                                                                                                                                                     | Args to upstream olminstall **`setup-dependencies.sh`**. **`-M`** skips observability operators only (cluster-observability, opentelemetry, tempo) - not a “minimal MaaS-only” profile; RHCL/Kuadrant still install via GitOps.                                                                                                                                                                                                                                                                                                  |
| `RHCL_OPERATOR_STARTING_CSV`      | from olminstall manifest                                                                                                                                                                                                 | MaaS RHCL pin; default read from `resources/install-rhcl-operator.yaml`, override via env                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `RHCL_OPERATOR_READY_TIMEOUT_SEC` | `600`                                                                                                                                                                                                                    | Wait for RHCL + authorino-operator CSVs after pin/upgrade                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `OLMINSTALL_CATALOG_NAME`         | `rhoai-catalog-dev`                                                                                                                                                                                                      | CatalogSource name used by upstream `install-operator.sh`                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `QUAY_PULL_SECRET_NAME`           | `rhoai-external-quay-secret`                                                                                                                                                                                             | Tenant secret mounted for `quay.io/rhoai` credentials (ITS may override per tenant)                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `PRODUCT`                         | `rhoai` (pipeline default); CLI default **test-only**                                                                                                                                                                    | **test-only** (omit `--product` or empty): skip EPHC and operator install; use with **`--external-kubeconfig`** or **`--external-kubeconfig-secret`** for smoke/BVT on an existing cluster. **`rhoai`** without external kubeconfig: EPHC provision + full install in-pipeline. **`rhoai`** with **`--external-kubeconfig`** or **`--external-kubeconfig-secret`**: install against the supplied cluster (skip EPHC). **`verify-operator-ready`** runs whenever a workload cluster is reachable (not gated on **`TEST_GATES`**). |
| `CLUSTER_SOURCE`                  | `EPHC` (ITS default for install) or `""`                                                                                                                                                                                 | **`EPHC`** - provision ephemeral cluster in-pipeline. **Secret name** (e.g. `rhoai-e2e-kubeconfig-…`) - user-provided cluster (`--external-kubeconfig` / `--external-kubeconfig-secret`). **`rhoai-e2e-s3-<name>`** - ROSA HCP install-data S3 (`--install-data-cluster`). **Empty** with test-only `PRODUCT` (empty) - no cluster.                                                                                                                                                                                                                                                                          |
| `STOP_CLUSTER_POST_BUILD`           | `false`                                                                                                                                                                                                                       | When **`true`** and **`CLUSTER_SOURCE`** is an external ROSA HCP cluster (not EPHC), a **`finally`** task stops the worker EC2 instances after the run (EC2-level hibernate; OCM/`rosa hibernate cluster` is unsupported on HCP). Default **`false`** leaves the cluster running. Start of a stopped cluster is always attempted automatically in **`external-cluster-ready`** (see [ROSA HCP lifecycle](#rosa-hcp-lifecycle)). Set via **`--stop-cluster-post-build`** or ITS param.                                            |
| `RHOAI_VERSION`                   | _(rhoai_e2e sets on trigger)_                                                                                                                                                                                            | Informational target RHOAI version for Konflux UI. **`3.5`** when passed via **`--rhoai-version`**; **`3.5 (default)`** when inferred from app/channel; **`n/a`** for **test-only `PRODUCT` (empty)**.                                                                                                                                                                                                                                                                                                                           |
| `OCP_VERSION`                     | _(rhoai_e2e sets on trigger)_                                                                                                                                                                                            | Informational OCP minor for Konflux UI. From **`--ocp-version`**, auto-detected from **`--external-kubeconfig`** when omitted (**`--product rhoai`** only), or **`latest (default)`** on ephemeral when neither applies. **`OCP_VERSION_PREFIX`** uses the same resolved minor for OpenShift CI provision.                                                                                                                                                                                                                       |
| `OCP_RELEASE_CHANNEL`             | `stable`                                                                                                                                                                                                                 | OpenShift CI payload stream: **`stable`** (GA), **`candidate`** (EC), **`nightly`**. Set via **`--ocp-channel`**. Independent of **`UPDATE_CHANNEL`**.                                                                                                                                                                                                                                                                                                                                                                           |
| `UPDATE_CHANNEL`                  | `stable` (pipeline default); ITS **`beta`** (rhoai sandbox); auto **`stable`** (2.x), **`stable-<x.y>`** (3.x+ GA), or **`beta`** (EA / no version); override with **`--rhoai-channel`** (e.g. **`stable-3.x`** rolling) | [OLM](../../doc/contributing-konflux-testing-rhoai.md#olm) subscription channel (install value). **`rhoai_e2e.py`** always patches the resolved channel on trigger.                                                                                                                                                                                                                                                                                                                                                              |
| `OPENDATAHUB_TESTS_REPO`          | `quay.io/opendatahub/opendatahub-tests`                                                                                                                                                                                  | Image repository (no tag) for [BVT](../../doc/contributing-konflux-testing-rhoai.md#bvt); tag derived from installed CSV when install ran, else from **`resolve_opendatahub_tests_image.py`** (empty version → `latest`)                                                                                                                                                                                                                                                                                                         |
| `FBC_STRUCTURAL`                  | pipeline **`false`**; all **`tekton/its/`** ITS **`true`**                                                                                                                                                               | When **`true`**, run Jenkins `rhoai-structural-tests` after **`extract-fbcf-image`**. Task **`onError: continue`**. CLI **`--structural`** also sets **`true`**.                                                                                                                                                                                                                                                                                                                                                                 |
| `RHOAI_RELEASES_REPO_URL`         | `https://gitlab.cee.redhat.com/ods/rhoai-releases.git`                                                                                                                                                                   | Git URL for FBC structural tests.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `RHOAI_RELEASES_REPO_REVISION`    | `master`                                                                                                                                                                                                                 | Branch/SHA of `rhoai-releases`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `TEST_GATES`                      | `bvt,smoke`                                                                                                                                                                                                              | Comma-separated **gate ids** from [`config/rhoai-e2e-tests-config.yaml`](config/rhoai-e2e-tests-config.yaml). **`bvt`** → **`bvt-health-checks`**; **`smoke`** / **`tier1`** → per-component **`test-*`** (both phases in one pytest run per component when selected together). Override via ITS or `rhoai_e2e.py --tests`.                                                                                                                                                                                                      |
| `COMPONENTS`                      | _(empty)_                                                                                                                                                                                                                | When **`smoke`** or **`tier1`** is selected: empty runs **all** catalog ids; comma list restricts. Ignored when neither is in **`TEST_GATES`**.                                                                                                                                                                                                                                                                                                                                                                                  |
| `COMPONENT_TEST_TIMEOUT`          | _(empty)_                                                                                                                                                                                                                | Per-component smoke timeout (for example `10m`, `90s`, `1h30m`). Set from CLI with `rhoai_e2e.py --test-timeout`. On timeout, that component is terminated and marked failed while preserving/importing xUnit output.                                                                                                                                                                                                                                                                                                            |
| `FAIL_FAST_DISABLED_COMPONENT`    | `true`                                                                                                                                                                                                                   | When `true`, skip pytest for smoke components **Removed** in the cluster DSC and emit one failing JUnit test per such component (other components still run). Override via ITS param `FAIL_FAST_DISABLED_COMPONENT: "false"` to run full pytest instead.                                                                                                                                                                                                                                                                         |

Sandbox development may override `SCRIPTS_*` / `OLMINSTALL_*` (and the ITS `resolverRef` URL/revision) so Konflux runs a pipeline revision that is not yet on `main`; see [`its-e2e-ephc-ocp421-dcy-plat.yaml`](tekton/its/its-e2e-ephc-ocp421-dcy-plat.yaml).

## Local CLI: `rhoai_e2e.py`

**Defaults:** test-only (omit `--product`) skips EPHC/install; use `--product rhoai` for full install. **`--tests`** selects gates independently (`bvt`, `smoke`, `tier1`). With **test-only (omit `--product`)** and no **`--external-kubeconfig`**, default **`bvt,smoke`** runs **placeholder BVT only** (smoke is skipped until a cluster secret is set).

From the repo root, invoke `python3 integration-tests/rhoai-e2e/rhoai_e2e.py` (paths shown below assume that working directory). With **no arguments**, it prints the same usage as `--help`. Use it for local Konflux rhoai-e2e workflows (trigger a run, watch logs, list runs, or query supported OCP). It can:

- List latest PipelineRuns for the selected app (`-l [N]`, default `10`), including archived runs from KubeArchive
- Apply the [ITS](../../doc/contributing-konflux-testing-rhoai.md#its) safely on repeated runs, or enable/disable in-tree ITS manifests (`--enable-its` / `--disable-its`)
- Resolve an image (explicit `--image`, **`--product rhoai`** with optional `--rhoai-version` and OCP-aware Konflux lookup via **`--ocp-version`** or external-kubeconfig auto-detect, or omit for **test-only (omit `--product`)** — no FBC snapshot; pipeline records **`n/a`**)
- Inject ITS overrides (`PRODUCT` from **`--product`**, `SCRIPTS_REPO_*`, `UPDATE_CHANNEL` from **`--rhoai-channel`**, `--tests` → ITS param `TEST_GATES`)
- Watch your latest owned PipelineRun or a specific one (`-w [PIPELINERUN]`), with KubeArchive fallback for runs pruned from the cluster
- Stop incomplete live rhoai-e2e PipelineRuns (`--delete-pending-pipelines`; optional `--stop-owned-running`, `--include-unowned-stuck`, `--dry-run`)
- Create a [PipelineRun](../../doc/contributing-konflux-testing-rhoai.md#pipelinerun) directly, stream logs, and print a Konflux URL summary

**Default is test-only (omit `--product`):** the ITS gets **test-only `PRODUCT` (empty)** - Konflux skips EPHC provisioning, operator install, and FBC snapshot parsing (`extract-fbcf-image` writes **`n/a`**; inline **`SNAPSHOT`** omits **`containerImage`** unless you pass **`--image`**). If **`TESTS`** includes **`bvt`**, **`bvt-health-checks`** still runs (placeholder JUnit when no cluster is available). Pass **`--product rhoai`** for a full install + EPHC BVT; those resolve the catalog from Konflux (or **`--image`**). Use **`--external-kubeconfig`** for install/BVT/smoke on a cluster you already have (see [External kubeconfig](#external-kubeconfig)).

Examples:

```bash
# Show usage (same as no arguments or --help)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --help

# Watch your latest owned rhoai-e2e PipelineRun
python3 integration-tests/rhoai-e2e/rhoai_e2e.py -w

# Watch a specific existing PipelineRun
python3 integration-tests/rhoai-e2e/rhoai_e2e.py -w e2e-cli-nmanos-ephc-rhoai-3.5ea2-smoke-xxxxx

# List latest PipelineRuns for selected app (default 10)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py -l

# List latest 20 PipelineRuns for selected app
python3 integration-tests/rhoai-e2e/rhoai_e2e.py -l 20

# Apply, one-shot verify, or remove an in-tree IntegrationTestScenario
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --enable-its e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi \
  --konflux-namespace rhoai-tenant --konflux-app testops-playpen
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --run-its e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi \
  --konflux-namespace rhoai-tenant --konflux-app testops-playpen
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --disable-its e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi \
  --konflux-namespace rhoai-tenant --konflux-app testops-playpen

# Show usage/help
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --help

# Latest FBCF across rhoai-v* apps
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai

# Pin exact image
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --image quay.io/rhoai/rhoai-fbc-fragment@sha256:<digest>

# Test scripts from a fork
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --konflux-repo https://github.com/you/odh-konflux-central.git \
  --konflux-branch your-feature-branch

# Resolve latest FBCF from a specific RHOAI version stream (any fragment on newest rhoai-v3-5* snapshot)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --rhoai-version 3.5

# RHOAI 3.5 EA.2 + OCP 4.21: Konflux component rhoai-fbc-fragment-ocp-421 (no tracer)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --product rhoai --rhoai-version 3.5-ea.2 --ocp-version 4.21

# EPHC install: pin cluster minor; EPHC resolves latest patch; FBC matches OCP fragment
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --product rhoai --rhoai-version 3.5-ea.2 --ocp-version 4.21 --tests bvt,smoke

# External cluster: auto-detect OCP from kubeconfig and pick matching FBC fragment
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --product rhoai --rhoai-version 3.5-ea.2 \
  --external-kubeconfig ~/.kube/my-cluster --tests bvt,smoke

# Override OLM channel
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --rhoai-channel beta

# Ephemeral OCP 5.0 EC (OCP 5.0 candidate; FBC rhoai-fbc-fragment-ocp-50)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --run-its e2e-ephc-ocp50-msrv-mrt-aip-ais --konflux-app testops-playpen \
  --ocp-version 5.0 --ocp-channel candidate

# OLM install + workbenches component smoke only (skip BVT and tier1)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --tests smoke --components workbenches

# Install + BVT health pytest only (omit smoke / tier1 tokens from TESTS)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --tests bvt

# Full default phases + tier1 no-op placeholder
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --tests bvt,smoke,tier1

# Custom phases file (same schema as rhoai-e2e-tests-config.yaml; needs PyYAML or yq)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai \
  --tests-config /path/to/my-rhoai-e2e-tests.yaml --tests bvt,smoke

# Existing cluster: tests only (no EPHC, no install; cluster prep in opendatahub-tests-prepare)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --external-kubeconfig ~/.kube/my-cluster \
  --tests bvt,smoke

# Existing external cluster: run dependency operators + cluster prep in install-dep-operators
# (opt-in for pooled QE clusters  -  RHCL/setup-dependencies before smoke)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --external-kubeconfig ~/.kube/my-cluster \
  --install-dependencies \
  --tests bvt,smoke --components model_server

# Existing cluster: install from snapshot FBCF then BVT
python3 integration-tests/rhoai-e2e/rhoai_e2e.py \
  --external-kubeconfig ~/.kube/my-cluster \
  --product rhoai --image quay.io/rhoai/rhoai-fbc-fragment@sha256:... --tests bvt

```

### OCP-aware RHOAI FBC resolution

For **`--product rhoai`**, **`rhoai_e2e.py`** resolves the catalog from **Konflux Snapshots** (not [tracer](https://github.com/rhods-devops-infra/tree/main/tools/tracer)). When **`--rhoai-version`** is set and an OCP minor is known (**`--ocp-version`**, or auto-detected from **`--external-kubeconfig`**), the CLI:

1. Maps the minor to a snapshot component name (**`4.21`** → **`rhoai-fbc-fragment-ocp-421`**; **`5.0`** → **`rhoai-fbc-fragment-ocp-50`**).
2. Finds matching **`rhoai-v*`** applications for the version prefix (for example **`3.5-ea.2`** → **`rhoai-v3-5-ea-2*`**; **`3.5`** → all **`rhoai-v3-5*`** apps).
3. Picks the **newest Snapshot** that lists that component’s **`containerImage`**.
4. Patches ITS **`RHOAI_FBC_NAME`**, inline **`SNAPSHOT`**, and **`OCP_VERSION`** / **`OCP_VERSION_PREFIX`**.

| Flags                                      | FBC selection                                                                         |
| ------------------------------------------ | ------------------------------------------------------------------------------------- |
| **`--rhoai-version 3.5-ea.2`** + OCP minor | Newest snapshot for **`rhoai-fbc-fragment-ocp-4XX`** on **`rhoai-v3-5-ea-2*`** apps   |
| **`--rhoai-version 3.5`** + OCP minor      | Same fragment name; newest snapshot across all **`rhoai-v3-5*`** apps (ea-1, ea-2, …) |
| **`--rhoai-version`** without OCP hint     | Legacy: newest FBC image on matching version apps (any fragment)                      |
| No **`--rhoai-version`**                   | Highest **`rhoai-v*`** application line, then newest snapshot                         |
| **test-only (omit `--product`)**           | No FBC resolution (unchanged)                                                         |
| **`--image @sha256:…`**                    | Explicit digest wins                                                                  |

**`--ocp-version`** with **`--external-kubeconfig`** is allowed for **`--product rhoai`** (optional override; omit to auto-detect). It is rejected for **test-only (omit `--product`)** (no catalog install).

### External kubeconfig

**`--external-kubeconfig PATH`** uploads a local kubeconfig as a tenant Secret (key **`kubeconfig`**) and sets pipeline param **`CLUSTER_SOURCE`** to that Secret name. Ephemeral **`provision-ephemeral-cluster`** / **`stage-ephemeral-kubeconfig`** are skipped. With **`--product rhoai`**, **`install-operator`** runs the same install steps against the mounted secret, then **`verify-operator-ready`** confirms the dashboard; with **test-only (omit `--product`)**, install is skipped and **`verify-operator-ready`** runs against the existing cluster before BVT/smoke.

**`--install-dependencies`** ( **test-only (omit `--product`)** only, requires **`--external-kubeconfig`** or **`--external-kubeconfig-secret`**, and **`--tests`** including **`smoke`** and/or **`tier1`**) sets **`INSTALL_DEPENDENCIES=true`**. The pipeline runs **`install-dep-operators`** ( **`setup-dependencies.sh`**, RHCL pin, Llama/Serverless when needed) and then **`prepare-component-cluster`** in that task. **`prepare-components-prerequisites-*`** in **`opendatahub-tests-prepare`** is skipped so prep is not duplicated. Default **test-only (omit `--product`)** without this flag still prepares the cluster only in **`opendatahub-tests-prepare`** (no **`install-dep-operators`**).

**`--external-kubeconfig-secret NAME`** uses a Secret you created manually (mutually exclusive with **`--external-kubeconfig`**). Env: **`OLMINSTALL_EXTERNAL_KUBECONFIG`**, **`OLMINSTALL_EXTERNAL_KUBECONFIG_SECRET`**.

### ROSA HCP lifecycle

External (non-EPHC) clusters that are ROSA HCP get EC2-level hibernation support, mirroring the cluster-operations skill (hosted clusters cannot be stopped via OCM/`rosa hibernate cluster`; `rosa edit machinepool --min-replicas=0` is rejected). "Zero running worker EC2s" is not a supported NodePool scale-to-zero (KCS 7135707; RHAI-60313 is proposed, not current). At PLR start we bring the existing cluster up (a hibernated one is resumed; cluster creation is a prerequisite - the S3 install-data path only loads credentials for an existing cluster, it does not create one); at PLR end the cluster is shut down only on opt-in.

- **Start is automatic.** In **`external-cluster-ready`**, after the idle-lock wait and before kubeconfig refresh, the **`start-rosa-hcp-cluster`** step runs **`install/rosa_hcp_lifecycle.py start`**, which resolves the cluster name (S3 `rhoai-e2e-s3-<name>` prefix, else a name recorded by a previous start on this run, else the bootstrap kubeconfig context; override with **`ROSA_HCP_CLUSTER_NAME`**) and lists worker EC2 instances by tag `api.openshift.com/name=<cluster>` + an instance profile containing **`worker`**. If every worker is **`stopped`**, they are terminated so the machine pools provision replacements; the step waits (poll 30s, cap **`ROSA_HCP_START_TIMEOUT_SEC`**, default 2400s) until `running >= previous_running + terminated` with none pending/stopping/stopped. If no stopped workers are found it exits immediately; if Vault AWS credentials (`apps/rhods-ci/aws/rosaCcsAdmin`) are missing it warns and proceeds. Region: **`ROSA_HCP_AWS_REGION`** pipeline param (wired into both lifecycle steps; default **`us-west-2`**), else **`AWS_DEFAULT_REGION`**. **Zero visible workers triggers the OCM nudge only for a confirmed ROSA HCP cluster** (S3 install-data sources, or OCM hypershift record found by name); anything else is left unchanged and the step succeeds.
- **Start records the resolved cluster name** on the shared workspace (**`.rhoai-e2e-rosa-hcp-cluster-name`**) so the finally stop can resolve it even if the refreshed kubeconfig is missing.
- **HCP remediation budget (full hibernation).** A fully hibernated pool (3 of 3 workers EC2-stopped) exceeds the machine-set `maxUnhealthy` budget (2 for a 3-replica pool), so OCM reports "Remediation is not allowed ... exceeding maxUnhealthy" and replacements are never created - terminate alone is not enough. The start step therefore also performs an **OCM node-pool replica nudge** (scale `workers` down one replica, poll, scale back up; deletes one dead machine so the reconciler can replace the rest). The token comes from **`ROSA_HCP_OCM_TOKEN`**, else Vault **`apps/data/rhods-ci/openshift:ocm-api-token`** (same credential Jenkins uses; the pipeline AppRole must be able to read it). That Vault value is an **offline refresh token** - it is exchanged at the SSO endpoint (`ROSA_HCP_OCM_TOKEN_URL`, default redhat-external realm; `ROSA_HCP_OCM_CLIENT_ID`, default `cloud-services`) exactly like Jenkins' `ocm login --token` flow; a stale refresh token yields 401 with a warning asking to refresh the Vault secret. **`ROSA_HCP_OCM_URL`** selects the OCM API (default **`https://api.openshift.com`** = production; staging: **`https://api.stage.openshift.com`**). **`ROSA_HCP_NODE_POOL`** overrides the pool id (default `workers`); **`ROSA_HCP_OCM_NUDGE=false`** disables the nudge. When no token is available the step fails fast (zero workers visible) or at timeout with manual remediation instructions; it never silently proceeds.
- **Parallel `finally` tasks are safe by marker, not by `runAfter`.** Konflux's admission webhook rejects `runAfter` under `spec.finally`, so **`stop-cluster-post-build`**, **`collect-diagnostics`**, and **`publish-results`** all run in parallel. **`stop-cluster-post-build`** waits (up to **`ROSA_HCP_STOP_WAIT_DIAGNOSTICS_SEC`**, default 600s) for the **`.collect-diagnostics-done`** marker before stopping workers - the same pattern **`publish-results`** uses before OCI upload - and is skipped entirely when diagnostics is skipped (**`CONFORMA_GATE!=pass`** or **`STRUCTURAL_TESTS_ONLY=true`**). **`stop-cluster-post-build`** does not touch the cluster API; **`publish-results`** does not depend on live nodes; only **`collect-diagnostics`** needs the API, and it is the one the stop waits for.
- **Stop is opt-in.** **`--stop-cluster-post-build`** (CLI) / ITS param **`STOP_CLUSTER_POST_BUILD: "true"`** makes a **`finally`** task (**`stop-cluster-post-build`**, `onError: continue`, waits up to **`ROSA_HCP_STOP_WAIT_DIAGNOSTICS_SEC`** (default 600s) for the **`.collect-diagnostics-done`** marker on the shared workspace - Konflux forbids **`runAfter`** under **`spec.finally`**; if the marker does not appear in time the task fails and does **not** stop workers) stop the worker EC2 instances after the run (**`ROSA_HCP_STOP_TIMEOUT_SEC`**, default 600s; **`ROSA_HCP_STOP_WAIT_DIAGNOSTICS_SEC=0`** disables the marker wait). Without the flag the cluster stays running. The stop task also refuses to act when this PLR did not acquire the external-cluster idle lock (marker **`.rhoai-e2e-cluster-acquired`** on the shared workspace, written by **`assert-external-cluster-idle`**; **not written when `--force-cluster-run` bypasses the wait**) - and it performs a zero-wait idle check at stop time, so a run that co-joined a shared cluster refuses to stop workers in use by another run. Root/EBS volumes are not pruned in-pipeline; use the cluster-operations skill (`--hibernate --prune-volumes`) for that. **Note:** the idle lock is not proof of exclusive use in `--force-cluster-run` co-join scenarios; forcing is unsupported when another run shares the cluster.
- **Configuration overrides.** **`ROSA_HCP_AWS_REGION`** is a pipeline parameter wired into both lifecycle steps (optional; default **`us-west-2`**). The rest of the **`ROSA_HCP_*`** overrides (`ROSA_HCP_OCM_URL`, `ROSA_HCP_NODE_POOL`, `ROSA_HCP_START_TIMEOUT_SEC`, `ROSA_HCP_STOP_*`, `ROSA_HCP_OCM_NUDGE`) are **local/dev-only** - setting them in the triggering shell does not configure the run.
- Scope is external clusters only; **EPHC is never stopped** (provisioned per run and garbage-collected by OpenShift CI).
- Mechanism is EC2 stop/terminate via boto3 (pip-installed on first use), not `rosa`/`ocm`; hosted control planes and expiration handling are untouched.
- Shared-cluster caution: stopping breaks every consumer of the cluster (olminstall/Jenkins, other e2e runs). Coordinate before enabling, and do not set it on ITS bindings shared with other consumers.

**EPHC triggers** (`--product rhoai` without external kubeconfig) set **`CLUSTER_SOURCE=EPHC`**.

**`--cleanup`** / **`--cleanup true`** runs [upstream olminstall `cleanup.sh`](https://gitlab.cee.redhat.com/data-hub/olminstall/-/blob/main/cleanup.sh) (`-t operator`) **locally** on **`--external-kubeconfig`** (maintenance mode — no PipelineRun). Mutually exclusive with trigger flags (`--tests`, `--product`, …). On a trigger run, only **`--cleanup false`** opts out of inferred pipeline **`CLEANUP`** (default **`true`** for **`rhoai`**, **`false`** for **test-only**; see **`infer_cleanup_param`** in **`suite/trigger_param_registry.py`**). Tekton **`cleanup-external`** runs the same script when **`CLEANUP=true`** on **`rhoai`** external installs. **Destructive**.

Operational notes:

- TaskRun pods must reach the API URL in the kubeconfig (network/firewall from Konflux workers).
- The Integration ServiceAccount needs **`get`** on the Secret in the tenant namespace.
- Treat uploaded kubeconfigs as sensitive; the CLI deletes Secrets it created on normal exit (not on Ctrl-C detach).
- **`--ocp-version`** with **`--external-kubeconfig`**: optional for **`--product rhoai`** (FBC fragment selection + ITS display); rejected for **test-only (omit `--product`)**. Omit **`--ocp-version`** on external **`rhoai`** installs to auto-detect the cluster minor from the kubeconfig.
- **External kubeconfig** with **`--product rhoai`** runs **`install-dep-operators`** before **`install-operator`** (same **`setup-dependencies.sh`** as EPHC). **`collect-diagnostics`** runs after every completed pipeline when a target kubeconfig is available (EPHC or external).

A full `rhoai_e2e.py` trigger or watch (including **`--tests bvt`**) will fail at **`oc whoami`** or **`ensure_konflux_cluster`** without a Konflux cluster - that is expected. **Local unit tests** (`make test` under `integration-tests/rhoai-e2e/`) run without `oc`. Use **`--external-kubeconfig PATH`** (or **`--external-kubeconfig-secret NAME`**) to run BVT/smoke against an existing cluster without EPHC provisioning (see [External kubeconfig](#external-kubeconfig) below).

Omit `--konflux-repo`/`--konflux-branch` to keep the ITS default Git source for the remote pipeline definition. If you see **`CouldntGetPipeline`** / **`tekton/pipelines/rhoai-e2e-pipeline.yaml`: file does not exist**, the default revision does not ship that path yet - use **`--konflux-repo`** + **`--konflux-branch`** on a fork/branch where `integration-tests/rhoai-e2e/tekton/pipelines/rhoai-e2e-pipeline.yaml` exists. Trigger mode prints a **WARN** when **`--konflux-repo` is set without `--konflux-branch`** (resolver revision may stay at the ITS YAML default, e.g. `main`); omitting both flags uses the committed ITS default with no such warning.

> **Concurrent runs:** The CLI does not take a cluster-side lock. If two users run the script simultaneously against the same namespace, both may create Snapshots and trigger separate PipelineRuns. **Trigger mode always starts a new run** (it does not attach to an already-running PipelineRun). If you still have a run in progress for the same app, the helper prints an **INFO** with a copy-pastable `-w <pipelinerun>` command so you can stream that run instead. Use `-w` (no name) to follow your newest owned rhoai-e2e run for `--konflux-app`, or `-w <pipelinerun>` for an explicit run. On normal exit the helper deletes your trigger Snapshot; **Ctrl-C while streaming logs only detaches locally** - the PipelineRun keeps running and the Snapshot is left in place. Deleting a Snapshot mid-run is non-fatal to the PipelineRun (which has already resolved the snapshot). To avoid confusion, coordinate with your team before triggering manually in a shared namespace.

If a freshly-created Snapshot takes time to trigger, `rhoai_e2e.py` waits up to `PR_APPEAR_TIMEOUT_SECONDS` (default `600`) for the corresponding PipelineRun before failing. On this timeout path, it keeps the test Snapshot so a delayed run can still be followed with `-w` (or `-w <name>` once the PipelineRun name is visible in the Konflux UI).

> **Archived runs (KubeArchive):** Completed PipelineRuns are pruned from the live cluster by Tekton Results / cluster GC shortly after completion. `-l` and `-w` automatically fall back to the [KubeArchive](https://konflux-ci.dev/architecture/core/pipeline-service/) REST API to retrieve pruned runs and replay their logs. The `KA_HOST` environment variable can override the KubeArchive endpoint if needed. If KubeArchive is unreachable, the script degrades gracefully to live-only data.

> **`--delete-pending-pipelines` (live cluster only):** Stops incomplete rhoai-e2e PipelineRuns still on the apiserver: Kueue/resolver **pending**, your **owned** incomplete runs (PipelineRun or Snapshot `rhoai-e2e.run-owner`), and optionally unowned runs stuck with **no TaskRuns** (`--include-unowned-stuck`). Running owned runs with tasks are skipped unless you pass `--stop-owned-running` (uses `tkn pipelinerun cancel` when available). Use `--dry-run` to list targets without cancel/delete.
>
> **Konflux UI ghosts (archived, not live):** Some pruned runs are archived in KubeArchive with `deletionTimestamp` set, Tekton finalizers still present, no `completionTime`, and `Succeeded=Unknown` (for example `ResolvingTaskRef`). Konflux Activity may list these as **Pending/Running** indefinitely. `oc delete` and this CLI **cannot** remove or fix those archive records (tenant KubeArchive API is read-only). **Do not** recreate a PipelineRun by the same name to “unstick” the UI - that adds a second archive row and duplicates the ghost. Ignore the stale rows or escalate to platform admin. When no live targets match, the command may list incomplete KubeArchive records for awareness only.

```bash
# Dry-run: show what would be stopped on-cluster
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --delete-pending-pipelines --dry-run

# Also cancel+delete your actively running owned run (Konflux Stop/Cancel equivalent)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --delete-pending-pipelines --stop-owned-running
```

For `--product rhoai`, use `--rhoai-version` in `x.y` form (for example `3.5`).

### Channel behavior for current `rhoai-v3-5-ea-1` FBCF

For a recent CI fragment image (`quay.io/rhoai/rhoai-fbc-fragment@sha256:5f5901d4...`, RHOAI v3.5.0), OLM channel heads are:

| Channel      | Latest operator                     |
| ------------ | ----------------------------------- |
| `stable`     | `rhods-operator.2.25.11` (2.x line) |
| `stable-3.x` | `rhods-operator.3.5.0`              |
| `stable-3.4` | `rhods-operator.3.4.3`              |
| `stable-3.5` | `rhods-operator.3.5.0`              |
| `beta`       | `rhods-operator.3.5.0-ea.2`         |
| `fast-3.x`   | `rhods-operator.3.3.1`              |

`rhoai_e2e.py` auto-selects a **pinned** channel from **`--rhoai-version`**: **`stable`** (2.x), **`stable-<x.y>`** (3.x+ GA, e.g. **`stable-3.3`**, **`stable-3.4`**), **`beta`** (EA builds or when version is omitted). For the **rolling** latest 3.x GA line, pass **`--rhoai-channel stable-3.x`** explicitly. Do not use bare **`stable`** for 3.x — it only carries 2.x.

Examples:

```bash
# Pinned 3.5 GA line (stable-3.5 on current FBCF)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --rhoai-version 3.5

# Pinned 3.3 line (not stable-3.x, which tracks latest 3.x GA)
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --rhoai-version 3.3

# Rolling latest 3.x GA
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --rhoai-channel stable-3.x

# No --rhoai-version: ITS / auto default beta
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai

# EA build
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --product rhoai --rhoai-version 3.5-ea.2
# or override:
python3 integration-tests/rhoai-e2e/rhoai_e2e.py --rhoai-channel beta
```

## Test phases configuration (`config/rhoai-e2e-tests-config.yaml`)

Phase ids, defaults, and which Tekton results (`RUN_SMOKE`, `RUN_BVT`, `RUN_TIER1`, …) each phase toggles live in [`config/rhoai-e2e-tests-config.yaml`](config/rhoai-e2e-tests-config.yaml). **`parse-pipeline-tests`** clones `SCRIPTS_REPO` into **`tests-shared/scripts-repo`** and evaluates that file at runtime.

**`artifactUpload`** in the same file controls OCI publish: **`ociSubdir`** (browser folder, default **`test-payload-results`**) and **`includePatterns`** (fnmatch globs, default **`*.xml`**, **`*.log`**, **`*.console.log`**). Workspace JUnit/logs live under **`tests-payload/results/`**; staged **`oc`** stays under **`tests-payload/.tools/`** and is excluded from upload.

When you add a new phase that should drive pipeline `when:` branches, extend **both** the YAML (`setsPipelineResults`) and [`tekton/pipelines/rhoai-e2e-pipeline.yaml`](tekton/pipelines/rhoai-e2e-pipeline.yaml) (new `results`, `parse-pipeline-tests` wiring, and tasks).

## Component smoke (`config/rhoai-e2e-components-smoke.yaml`)

When **`smoke`** and/or **`tier1`** is in **`TESTS`**, each **`test-<component>`** pipeline task runs **one** component test session (pytest, golang, Cypress, or Playwright per catalog `runner`). Each component remains its own Konflux DAG node; phases are not separate pipeline cycles. See [`suite/component_phases.py`](suite/component_phases.py), [`runners/run_component_pytest.py`](runners/run_component_pytest.py), and [`runners/run_component_golang.py`](runners/run_component_golang.py).

The catalog is **[`config/rhoai-e2e-components-smoke.yaml`](config/rhoai-e2e-components-smoke.yaml)** in this repo (`COMPONENTS_CONFIG` after `SCRIPTS_REPO` clone). Konflux **does not** clone the TestOps Jenkins repo at smoke runtime. Entries use **schemaVersion 2**: a **`component:`** block (manual mirror of shift-left `main.yaml` from TestOps Jenkins `resources/configs/components-testing/components/<name>/`) plus Konflux-only **`konflux:`** extensions. **ods-ci is not invoked** from Konflux rhoai-e2e.

**DSC at install:** [`config/rhoai-e2e-dsc-install.yaml`](config/rhoai-e2e-dsc-install.yaml) maps smoke catalog ids to DSC `spec.components` keys and version bands (Jenkins `generateTestConfigFile` / odhcluster parity). [`install/dsc_install_policy.py`](install/dsc_install_policy.py) resolves Managed vs Removed at `install-rhoai`; component prep enables Managed before pytest. When `OPERATOR_VERSION` is known, [`install/rhoai_dsc_chart_validate.py`](install/rhoai_dsc_chart_validate.py) loads the rhods-operator `DataScienceCluster` sample YAML (v2/v3 probe on the release git ref; promotion-gate / `RhoaiDscComponentsResolver` parity), derives `COMPONENT_NAMES` policy from explicit sample states, merges `installPolicy.promotionGateComponentsOverride` (Jenkins `PROMOTION_GATE_COMPONENTS_OVERRIDE`), validates smoke-managed keys (`DSC_CHART_VALIDATE`, default on), and unions sample `Removed` keys with `versionBands.installRemoved` at install when the version band matches.

### Version → test container (dynamic + gates + pins)

| Rule         | Behavior                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Default**  | Installed operator CSV → `opendatahub-tests` tag via [`steps/resolve_opendatahub_tests_image.py`](steps/resolve_opendatahub_tests_image.py) (mirrors Jenkins BVT).                                                                                                                                                                                                                                                                                                                                                                                                                |
| **Gates**    | `component.enablement.minRhoai` / `maxRhoai` enforced in [`steps/export_component_plan.py`](steps/export_component_plan.py) during **`opendatahub-tests-prepare`**; [`steps/refresh_component_smoke_flags.py`](steps/refresh_component_smoke_flags.py) runs in the **`opendatahub-tests-prepare`** `finally` step and publishes `RUN_SMOKE_<id>` so unselected or version-unsupported components are **grey-skipped** in the Konflux DAG. `test-*` PipelineTasks use `when: RUN_SMOKE_<id>` from prepare results (per catalog id, including granular `ai_safety_*` on RHOAI 3.5+). |
| **Pins**     | `konflux.opendatahubTestsImage` (e.g. `maas_billing:3.5`) or `runner.image` for golang/mlflow images.                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| **Override** | `--tests-rhoai-version` → ITS param `OLMINSTALL_TESTS_VERSION_OVERRIDE` for external runs.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |

Do **not** use `--konflux-branch` for test image selection (that only selects pipeline script revision).

### Upstream provenance convention

When tracing Konflux smoke back to TestOps Jenkins (GitLab **`ods/jenkins`**):

1. **`konflux.description`** in [`config/rhoai-e2e-components-smoke.yaml`](config/rhoai-e2e-components-smoke.yaml) - upstream path (`components/<name>/main.yaml`) or job name (`job dashboard-e2e-tests`) only. No build numbers or Konflux runtime details.
2. **Konflux behavior** - `konflux:` block (runners, timeouts, vault keys, `cypress.gates`, pass rates) plus Tekton tasks and Python helpers.
3. **Full parity matrix** - tables in this README; do not duplicate in pipeline task YAML or generated descriptions beyond the auto-appended upstream pointer.

Per-component Konflux task descriptions are generated from the smoke catalog into `tekton/tasks/generated/component-<id>.yaml` (see `python3 -m suite.generate_component_tekton_tasks`). The pipeline `pathInRepo` for each `test-*` task points at those files so the Konflux Details panel shows framework, image, commands, and timeouts for that component.

**Regenerate** after editing `config/rhoai-e2e-components-smoke.yaml` or any base `tekton/tasks/task-component-*.yaml`, then commit `tekton/tasks/generated/` and any pipeline `pathInRepo` changes:

```bash
cd integration-tests/rhoai-e2e && python3 -m suite.generate_component_tekton_tasks
```

Drift tests: `unit_tests/suite/test_pipeline_catalog_consistency.py` and `unit_tests/suite/test_component_task_description.py` (includes regen-vs-committed check).

### Maintaining the catalog (manual copy from Jenkins)

The catalog is **not** generated or synced automatically. When TestOps Jenkins changes a component’s shift-left config:

1. Check out the TestOps Jenkins repo (GitLab **`ods/jenkins`**).
2. Open **`resources/configs/components-testing/components/<name>/main.yaml`** for that component.
3. Copy pytest-related fields into the matching **`component:`** block in [`config/rhoai-e2e-components-smoke.yaml`](config/rhoai-e2e-components-smoke.yaml): `merge.metadata`, `merge.image.args`, `merge.qualityGatesMap`, `konfluxRepoMapKeys`, and related enablement fields.
4. Update **`konflux:`** only when Konflux pipeline behavior should change (timeouts, `minPassRateForSuccess`, `requiresShiftLeftEnv`, custom runners, etc.).

Optional drift check (local maintainer tool, requires a Jenkins checkout):

```bash
cd integration-tests/rhoai-e2e
JENKINS_REPO=/path/to/ods/jenkins python3 -m suite.verify_catalog_parity
```

Compares each catalog `component:` slice to `resources/configs/components-testing/components/<name>/main.yaml`.

| Param / task                              | Role                                                                                                                                                                                                                                                                                                              |
| ----------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `TESTS=smoke` or `tier1` or `smoke,tier1` | Enables **`opendatahub-tests-prepare`** + per-component **`test-*`** (one DAG task per component; phases combined per pytest run)                                                                                                                                                                                 |
| `COMPONENTS`                              | Empty = all catalog components; comma list = subset only                                                                                                                                                                                                                                                          |
| `install-dep-operators`                   | When **`RUN_INSTALL_DEP_OPERATORS`**: `setup-dependencies.sh`, RHCL CSV pin + `post-install-rhcl`, Service Mesh Operator 3 + MariaDB (applied when missing, like Jenkins InstallDeps), Serverless/Llama sidecars; on **test-only `PRODUCT` (empty)** only with **`--install-dependencies`** or **`PRODUCT=rhoai`/`odh`** reinstall; prepare probes MaaS deps and fails with retrigger hint if missing |

### Jenkins parity: `install-dep-operators` vs TestOps InstallDeps

| Topic               | Jenkins (TestOps)                                                                                                         | Konflux `install-dep-operators`                                                                                                                                                          |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Entry               | ods-ci Robot **`InstallDeps`** during deploy; **`INSTALL_AUTHORINO_DEPENDENCY`** toggles standalone Authorino on 2.x jobs | Direct **`setup-dependencies.sh`** via [`install/install_minimal_deps.py`](install/install_minimal_deps.py)                                                                              |
| RHOAI 3.x Authorino | Generated jobs set **`installAuthorino=false`** (RHCL bundle via gitops instead)                                          | RHCL deps when **`RUN_INSTALL_DEP_OPERATORS`** (reinstall or **`--install-dependencies`** on existing)                                                                                   |
| GitOps branch       | **`GITOPS_REPO_BRANCH`** job param                                                                                        | Pipeline param **`OLMINSTALL_GITOPS_BRANCH`** → `setup-dependencies.sh -b`                                                                                                               |
| RHCL CSV            | rhoai-e2e **`install-rhcl-operator.yaml`** (`startingCSV`) on direct install paths                                        | Read from cloned rhoai-e2e manifest; patch Subscription when pooled cluster has unpinned RHCL                                                                                            |
| Post-install RHCL   | **`post-install-rhcl-operator.sh`** after RHCL CSV (Kuadrant wait + Authorino TLS)                                        | Same script from **`ensure_maas_rhcl_dependency_stack()`** in install-dep-operators (not deferred to prepare-only)                                                                       |
| SM3 / MariaDB       | TestOps GenRHOAI / olminstall apply **`servicemeshoperator3`** (stable, redhat-operators) and **`mariadb-operator`** (alpha, community-operators, `startingCSV: mariadb-operator.v25.8.2`) unconditionally | Konflux `ensure_servicemesh_operator()` / `ensure_mariadb_operator()` in install-dep-operators: apply when missing (like Jenkins), otherwise skip apply; both approve pending InstallPlans + wait for CSV Succeeded |
| Failure policy      | Deploy job fails when deps/install fail                                                                                   | MaaS/smoke-selected deps **fail** `install-dep-operators`; product install without MaaS smoke **warns** on partial deps issues and **`verify-operator-ready`** gates dashboard readiness |

Disconnected-cluster **`install-operator.sh rhcl-operator`** is out of scope for Konflux rhoai-e2e.
| `opendatahub-tests-prepare` | When BVT/smoke/tier1 selected: kubeconfig, resolve `opendatahub-tests` image, smoke plan + prereqs, and (`finally`) component run flags `RUN_SMOKE_<id>` (scripts from **`tests-shared/scripts-repo`**); hard-stops on failure |

**Smoke catalog (shift-left parity; `cluster_health` / `operator_health` are BVT only):**

| Catalog id              | TestOps Jenkins upstream                     | Konflux runner                                              | Pass rate                                                          |
| ----------------------- | -------------------------------------------- | ----------------------------------------------------------- | ------------------------------------------------------------------ |
| `workbenches`           | `components/workbenches/main.yaml`           | `tests/workbenches/` `-m smoke`                             | `minPassRateForSuccess` **90%**                                    |
| `model_registry`        | `components/ai-hub/main.yaml`                | `tests/ai_hub/` `-m smoke`                                  | -                                                                  |
| `model_server`          | `components/model-server/main.yaml`          | `tests/model_serving/model_server/` `-m smoke`              | -                                                                  |
| `model_runtime`         | `components/model-runtime/main.yaml`         | `tests/model_serving/model_runtime/` `-m smoke`             | -                                                                  |
| `maas_billing`          | `components/maas_billing/main.yaml`          | `tests/model_serving/maas_billing/` `-m smoke`              | -                                                                  |
| `ai_pipelines`          | `components/ai-pipelines/main.yaml`          | `ds-pipelines-tests` `test-run.sh --label-filter=Smoke`     | -                                                                  |
| `kuberay`               | `components/kuberay/main.yaml`               | `kuberay-tests` `run-tests.sh -testTier=Smoke`              | -                                                                  |
| `mlflow`                | `components/mlflow/main.yaml`                | `mlflow-tests` `test-run.sh -m smoke`                       | -                                                                  |
| `ogx`                   | `components/ogx/main.yaml`                   | `tests/ogx/` `-m smoke`                                     | -                                                                  |
| `ai_safety_evalhub`     | `components/model-explainability/main.yaml`  | `tests/ai_safety/evalhub/` `-m smoke`                       | gate ≥3.5                                                          |
| `ai_safety_guardrails`  | `components/model-explainability/main.yaml`  | `tests/ai_safety/nemo_guardrails/` `-m smoke`               | gate ≥3.5                                                          |
| `ai_safety_lmeval`      | `components/model-explainability/main.yaml`  | `tests/ai_safety/lm_eval/` `-m smoke`                       | gate ≥3.5                                                          |
| `ai_safety_trustyai_operator` | `components/model-explainability/main.yaml` | `tests/ai_safety/trustyai_operator/` `-m smoke`            | gate ≥3.5                                                          |
| `ai_safety_trustyai_service` | `components/model-explainability/main.yaml` | `tests/ai_safety/trustyai_service/` `-m smoke`            | gate ≥3.5                                                          |
| `dashboard_cypress`     | `job dashboard-e2e-tests`                    | `cypress-e2e-image` + clone `odh-dashboard`; `@SmokeSet1-5` | `minPassRateForSuccess` **90%**; vault `envfile-dashboard-cypress` |
| `trainer`               | `components/trainer/main.yaml`               | `distributed-workloads-tests` `./trainer` `-testTier=Smoke` | gate ≥3.2                                                          |
| `spark_operator`        | `components/spark-operator/main.yaml`        | `opendatahub-operator-e2e` `--test-component=sparkoperator` | gate ≥3.4                                                          |
| `workbench_images`      | `job workbench-images-tests`                 | Playwright `--grep @smoke`                                  | -                                                                  |
| `codeflare_sdk`         | `components/codeflare-sdk/main.yaml`         | `codeflare-sdk-tests` `run-tests.sh -m smoke`               | vault `envfile-codeflare-sdk`                                      |
| `platform`              | `components/platform/main.yaml`              | `opendatahub-operator-e2e` `run_e2e_tests.sh` `--tag=Smoke` | gate ≥3.3; **`runOrder: last`**                                    |

**Notes:**

- **`COMPONENTS` empty** (default): smoke runs for **every** catalog id (25 rows).
- **`--components workbenches,model_registry`**: smoke runs only for those ids (still uses each entry’s smoke marker).
- **`model_server`**, **`model_runtime`**, **`maas_billing`** may fail on pooled external clusters without ods-ci vault or MaaS - use **`--components`** to subset when needed.

### TestOps Jenkins shift-left parity

The **`component:`** slices in [`config/rhoai-e2e-components-smoke.yaml`](config/rhoai-e2e-components-smoke.yaml) are a **manual** mirror of pytest-related fields from TestOps Jenkins (`resources/configs/components-testing/components/<name>/main.yaml`, internal GitLab `ods/jenkins`). Konflux rhoai-e2e covers the **opendatahub-tests** subset only; the full Jenkins matrix is broader.

| Legacy shift-left stage                   | Konflux rhoai-e2e smoke catalog                                                                                                   |
| ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| validateHealth (BVT pytest)               | **`bvt`** gate (`cluster_health` + `operator_health`, ~5 tests)                                                                   |
| Robot operator checks (pre-pytest)        | Not in Konflux (Robot / ods-ci)                                                                                                   |
| ai-hub (model registry) pytest            | **`model_registry`**: same `-m smoke` on `tests/ai_hub/`                                                                          |
| ai-safety pytest                          | **`ai_safety_evalhub`** / **`ai_safety_guardrails`** / **`ai_safety_lmeval`** / **`ai_safety_trustyai_*`**: granular `-m smoke`   |
| workbenches pytest                        | **`workbenches`**: same `-m smoke`                                                                                                |
| model-server, model-runtime, maas_billing | Same catalog ids (when **`COMPONENTS`** empty)                                                                                    |
| ai-pipelines (`ds-pipelines-tests`)       | **`ai_pipelines`** in smoke catalog (`tests/ai_pipelines/` `-m smoke`)                                                            |
| kuberay (`kuberay-tests`)                 | **`kuberay`** in smoke catalog (`run-tests.sh -testTier=Smoke`)                                                                   |
| mlflow (`mlflow-tests`)                   | **`mlflow`** in smoke catalog (`test-run.sh -m smoke`)                                                                            |
| ogx                                       | **`ogx`** in smoke catalog (version gates)                                                                                        |
| trainer                                   | **`trainer`**: `distributed-workloads-tests` golang                                                                               |
| spark-operator, platform                  | **`spark_operator`**, **`platform`**: `opendatahub-operator-e2e` golang                                                           |
| workbench-images                          | **`workbench_images`**: Playwright ([`tekton/tasks/task-component-playwright.yaml`](tekton/tasks/task-component-playwright.yaml)) |
| codeflare-sdk                             | **`codeflare_sdk`**: `codeflare-sdk-tests` external-pytest                                                                        |
| dashboard-e2e-tests                       | **`dashboard_cypress`**: runtime clone + `cypress-e2e-image`; vault `envfile-dashboard-cypress`                                   |

Per-component **pytest** counts match the legacy runner when the same marker and path are used. Non-pytest catalog entries (golang, Cypress, Playwright) use dedicated `runner` images documented in the table above. Konflux runs look smaller when:

| Factor           | Legacy shift-left (all enabled stages)               | Typical Konflux run                                                                 |
| ---------------- | ---------------------------------------------------- | ----------------------------------------------------------------------------------- |
| Components       | All enabled pytest stages (~16)                      | **`COMPONENTS`** empty = **25** catalog ids; **`--components a,b,c`** = subset only |
| Health gates     | BVT before components                                | Only when **`--tests bvt,smoke`** (or ITS includes **`bvt`**)                       |
| Non-pytest tiers | Robot, golang, Playwright, component-specific images | Same runners in catalog (`runner.type` golang / cypress / playwright)               |

Example: **`--tests smoke --components workbenches,model_registry,ai_safety_lmeval`** runs a small subset, not the full matrix. For catalog parity omit **`--components`** (all 25 ids).

**Infra-blocked verify (revisit only when external prerequisites land):** `maas_billing`, `mlflow`, `model_registry`, `kuberay` on pooled psi-23; `dashboard_cypress` needs vault `envfile-dashboard-cypress` and reachable dashboard gateway URL.

**Deferred (not in catalog):** customer-workflows, \*-upstream (Robot/make). feast / mcp_lifecycle_operator / agent_ops / rhai_db_operator are in the catalog with `runner.type: pending` (red-by-design until their frameworks land on `main`); `ai_gateway` runs pytest.

To add a component: extend [`config/rhoai-e2e-components-smoke.yaml`](config/rhoai-e2e-components-smoke.yaml), then `--tests smoke --components <id>`.

## Rebasing on upstream `main`

[opendatahub-io/odh-konflux-central#362](https://github.com/opendatahub-io/odh-konflux-central/pull/362) is merged. For follow-up work, rebase (or branch) from current upstream `main`:

```bash
git fetch upstream
git rebase upstream/main
# or: git switch -c my-feature upstream/main
```

To base a branch on another open upstream PR, fetch its head by number (`N`):

```bash
git fetch upstream pull/N/head:pr-upstream-N
git switch -c my-follow-up pr-upstream-N
```

## BVT on an existing cluster (outside this CLI)

BVT pytest (`cluster_health` / `operator_health`) runs when `bvt` is included in `TESTS`. Task **`bvt-health-checks`** branches internally for EPHC, external, or placeholder paths. See [`tekton/pipelines/rhoai-e2e-pipeline.yaml`](tekton/pipelines/rhoai-e2e-pipeline.yaml) for step-level `when:` rules.

## Failure diagnostics vs BVT logs

On every completed pipeline run after the cluster is ready, **collect-diagnostics** writes:

| Output                                                                                                                      | When                                                                                                                                    |
| --------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| **`/diag/triage/`**                                                                                                         | Always (default) - status report, events, operator highlights; pod logs use **`oc logs --since-time=<PipelineRun start>`**              |
| **`tests-payload/results/{product}-{version?}-{cluster?}-diagnostic-{datetime}.log`**                                       | Merged triage + dependency install + pod logs (product/version from cluster CSV)                                                        |
| **`/diag/rhoai-cr-status/`**                                                                                                | Always - `DSC` / `DSCInitialization` get + describe                                                                                     |
| **`csv.yaml`**, **`subscription-describe.txt`**, **`operator-install-resources.yaml`**, **`olm-bundle-unpack-summary.txt`** | When **`PRODUCT`** is **`rhoai`** or **`odh`** (operator install path ran); unpack details follow each Subscription's `sourceNamespace` |
| **`inspect-ns-operator/`** (`oc adm inspect`)                                                                               | When **`install-operator`** **Failed** or overall pipeline **Failed** (override with **`DIAG_COLLECT_ADM_INSPECT`**)                    |

Env: **`PIPELINE_RUN_NAME`** (in-cluster API lookup for pod log `--since-time`), **`INSTALL_DEP_OPERATORS_STATUS`**, **`DIAG_POD_LOG_MAX_BYTES`**, **`DIAG_ISSUES_SUMMARY_MAX_LINES`**.

When RHOAI is not installed yet (dependency install failure), **dependency install status/events/pod logs** are collected from `kuadrant-system`, `cert-manager`, `openshift-keda`, OLM namespaces, etc. The same report is echoed to the **Tekton step log** (Konflux UI) and uploaded as the OCI artifact.

**`publish-results`** waits on **`.collect-diagnostics-done`** before OCI upload so the diagnostic log is not missed when finally tasks run in parallel.

A **small** `DIAGNOSTICS_MANIFEST` Tekton result leads with the **issues summary** and status snippets. Full triage (including pod logs since pipeline start) is in **`{product}-{version?}-{cluster?}-diagnostic-{datetime}.log`** in the OCI artifact browser (e.g. `rhoai-2.4.1-ods-qe-psi-07-diagnostic-2026-06-24T112510Z.log`).

## Slack notifications

The **`publish-results`** task posts to Slack (step **`send-notification`**) when **`SLACK_WEBHOOK_URL`** is set. The message uses aggregate pipeline task status (`Succeeded` when every non-finally task that ran has succeeded; optional phases skipped via `TESTS` do not count as failure). Create an optional Secret in the tenant namespace:

```text
Name: slack-webhook
Key:  webhook-url   (full Slack incoming webhook URL)
```

If the Secret is absent, the step logs the message and exits without failing the run.

## Unit tests (pipeline)

Pytest tests for rhoai-e2e **pipeline scripts and helpers** (CLI, Tekton step logic, YAML generation, orchestration). They are **not** the cluster integration runs: operator install, BVT, and RHOAI component smoke (`bvt-health-checks`, `test-*`, …) execute only in Konflux PipelineRuns against a live cluster.

From `integration-tests/rhoai-e2e/` (no `oc` required):

```bash
make deps       # once per venv
make test
make test-cli   # CLI tests only
```

Or from the repo root:

```bash
make -C integration-tests/rhoai-e2e deps
make -C integration-tests/rhoai-e2e test
make -C integration-tests/rhoai-e2e test-cli
```

Or use pytest directly:

```bash
pip install -r integration-tests/rhoai-e2e/requirements.txt
cd integration-tests/rhoai-e2e
make test          # parallel (-n auto), verbose, 10s per-test timeout, durations summary
make test-serial   # single process when debugging flakes
pytest unit_tests/runners/test_rhoai_e2e_cli.py -v --timeout=30
```

[`pytest.ini`](pytest.ini) sets `testpaths = unit_tests`, `pythonpath = .`, and a **10s per-test timeout** (`pytest-timeout`). Override with `PYTEST_TIMEOUT=30 make test` or `@pytest.mark.timeout(60)` on opt-in slow tests.

**Unit test imports:** prefer production package paths (`from runners.cli…`, `from suite…`). Use `from unit_tests._paths import REPO_ROOT` (or `RHOAI_E2E_ROOT`) only when a test needs repo roots; do not call `ensure_rhoai_e2e_path()` in test modules.

**Automated PR review:** [`.coderabbit.yaml`](../../.coderabbit.yaml) is repo-wide; it skips rhoai-e2e generated Tekton tasks and `unit_tests/**`. Rely on `make test` in CI and local runs for unit tests.

### Python packages

Packages are top-level under `integration-tests/rhoai-e2e/` (Tekton invokes `python -m steps.<module>` or `python -m runners.<module>` from `SCRIPTS_REPO_ROOT` / `RHOAI_E2E_DIR`). See [Directory layout](#directory-layout).

| Package                              | Role                                                                                                                                                                       |
| ------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [`steps/`](steps/)                   | Tekton step entrypoints (flags, kubeconfig, diagnostics, `TEST_OUTPUT`)                                                                                                    |
| [`runners/`](runners/)               | BVT and per-component test runners; [`runners/cli/`](runners/cli/) backs `rhoai_e2e.py`                                                                                    |
| [`runners/report/`](runners/report/) | JUnit/UI summary, Slack, artifact URLs, ITS prune helper                                                                                                                   |
| [`suite/`](suite/)                   | Catalog, plan, phases, constants, tests-config parsing                                                                                                                     |
| [`install/`](install/)               | OLM install, pull secret, dependency operators, DSC policy                                                                                                                 |
| [`k8s/`](k8s/)                       | `oc` utilities, external kubeconfig, cluster probes                                                                                                                        |
| [`components/`](components/)         | Component-specific prereqs (e.g. [`maas_billing/`](components/maas_billing/) - gateway, DB, UWM, AuthPolicy; RHCL stack in [`install/rhcl_deps.py`](install/rhcl_deps.py)) |

Per-component catalog gates (**`smoke`**, **`tier1`**) share one pytest runner; **BVT** is separate.

| Module                                                                   | Role                                                                                        |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------- |
| [`runners/run_bvt_pytest.py`](runners/run_bvt_pytest.py)                 | Tekton: BVT (`cluster_health` / `operator_health`)                                          |
| [`runners/run_component_pytest.py`](runners/run_component_pytest.py)     | Tekton: per-component opendatahub-tests (smoke and/or tier1 markers)                        |
| [`suite/component_catalog.py`](suite/component_catalog.py)               | Load [`config/rhoai-e2e-components-smoke.yaml`](config/rhoai-e2e-components-smoke.yaml)     |
| [`suite/verify_catalog_parity.py`](suite/verify_catalog_parity.py)       | Local maintainer check: catalog `component:` slices vs Jenkins `main.yaml` (`JENKINS_REPO`) |
| [`suite/component_plan.py`](suite/component_plan.py)                     | Validate/normalize `COMPONENTS` selection                                                   |
| [`suite/component_phases.py`](suite/component_phases.py)                 | Map `TESTS` phases to combined pytest `-m` expressions                                      |
| [`runners/component_cluster_prep.py`](runners/component_cluster_prep.py) | Tekton: cluster prep before component pytest                                                |
| [`suite/component_dsc_gate.py`](suite/component_dsc_gate.py)             | DSC Removed check before component pytest                                                   |
| [`runners/orchestrator.py`](runners/orchestrator.py)                     | Prereq orchestration for catalog components                                                 |

## Cluster rollout (breaking rename)

The harness was renamed from **`olminstall`** to **`rhoai-e2e`** with **no backward compatibility**. After merging this change, coordinate cluster updates:

1. **Recreate tenant Secrets** using the new prefixes (examples):
   - **`rhoai-e2e-kubeconfig-rh-nightly-pm`** (replaces `olminstall-kubeconfig-*`)
   - **`rhoai-e2e-external-*`** pull-secret / credential secrets
   - **`rhoai-e2e-rosa-hcp-kyverno`** when Kyverno policy bundles are used
2. **Re-apply in-tree ITS** — `resolverRef.params.pathInRepo` references the colocated `integration-tests/rhoai-e2e/tekton/its/its-*.yaml` manifests (`--enable-its e2e-*`).
3. **Konflux-rhoai1 rename** — delete the old ITS before enabling the replacement: `oc delete integrationtestscenario -n rhoai-tenant e2e-konflux-rhoai1-ocp422` (its `main` resolver path no longer exists), then `--enable-its e2e-konflux-rhoai1-ocp50`.
4. **Update local scripts/bookmarks** — entrypoint is **`integration-tests/rhoai-e2e/rhoai_e2e.py`**; pipeline label is **`rhoai-e2e-test`** (not `odh-olminstall-test`).

**Upstream olminstall boundary (unchanged):** Tekton tasks **`olminstall-install-operator`** and **`olminstall-install-dep-operators`** still clone [data-hub/olminstall.git](https://gitlab.cee.redhat.com/data-hub/olminstall.git) at **`/workspace/olminstall`** using **`OLMINSTALL_*`** pipeline params.

## Task image (`rhoai-task-toolset:rhoai-e2e`)

**Status: published and digest-pinned in this change.** `quay.io/rhoai/rhoai-task-toolset:rhoai-e2e@sha256:644214287db55d3018b711e54cd325df282c870b02fb0dbc286e5f39b37e0110` (published 2026-12-29 by the Build Integration Test Images run for the image PR merge) now backs every rhoai-e2e Tekton step. Before merging this flip, one representative PipelineRun in the target namespace must verify: image pull, bundled CLIs, workspace writes (also non-root UID), internal GitLab clone with TLS verification + the tenant-approved CA bundle, and an x86-64-v3 worker.

[`Dockerfile.rhoai-e2e`](Dockerfile.rhoai-e2e) builds the rhoai-e2e task image:

- Base: `registry.access.redhat.com/ubi10/python-312-minimal:10.3` (Python 3.12). UBI 10 amd64 requires an x86-64-v3 CPU; the build is amd64-only and ships amd64 CLI binaries.
- OpenShift client `oc` + `kubectl` 4.21.47, sha256-verified from the release-specific mirror directory (`ocp/4.21.47/`); `git`, `skopeo`, `jq`, `yq`, `curl`, `tar`, `gzip`, `openssl`, `unzip`, `which`, `bash`.
- Python inner tools come from [`requirements.image.txt`](requirements.image.txt), a hash-checked lock (`pip3 install --require-hashes`) - a tampered or drifting distribution fails the build; pins alone would not guarantee identical artifacts. Refresh the lock deliberately (header of that file), then rebuild and re-verify before pushing.
- Runtime dependency fallbacks in the step scripts are unchanged from main; they install on demand into a scratch target only when a package is missing.
- Build as root for Tekton volume-write compatibility (kept only if the non-root check below fails; otherwise switch during the flip). konflux-test stays for the Cypress in-cluster preflight (curl-only) and for steps on `rhoai-task-toolset:its`.

**Publishing:** main owns the shared tag. [`.github/workflows/build-integration-images.yml`](../../.github/workflows/build-integration-images.yml) builds and pushes to `quay.io/rhoai/rhoai-task-toolset:<tag>` only for pushes to `main`; PRs get a build-and-smoke check (amd64 build, no push, no registry login); manual republish via `workflow_dispatch` is main-only with explicit git-tracked paths. Refresh the pinned digest in the tekton yamls after each intentional rebuild.

**Before merging this flip:** run one representative PipelineRun in the target Konflux namespace using the exact published digest. Verify:

- the task pulls the image and runs the bundled CLIs (`oc`, `git`, `skopeo`, `yq`, python 3.12);
- the task writes to its mounted workspace;
- clones from internal GitLab succeed with TLS verification **enabled** and the tenant-approved CA bundle (not `OLMINSTALL_ALLOW_GIT_SSLVERIFY_FALSE=1`) - the image does not ship the RH IT CA, so the approved bundle must be mounted/available at runtime or baked in deliberately. If TLS-verified clones cannot be made to work, stop and escalate;
- the task works when run as a **non-root UID** (the image defaults to root for Tekton mount compatibility). If non-root fails on workspace writes or tools, keep root only as a documented exception in this README and in the follow-up PR description, with the specific failing evidence;
- the target workers support x86-64-v3 (UBI 10 amd64 requirement).

Then flip the references and pin the digest.

## Maintenance

- **Image digest pins** - Some steps in [`tekton/pipelines/rhoai-e2e-pipeline.yaml`](tekton/pipelines/rhoai-e2e-pipeline.yaml) pin tool images by digest (e.g. `rhoai-task-toolset:rhoai-e2e` once flipped, see [Task image](#task-image-rhoai-task-toolsetrhoai-e2e)) so runs stay reproducible; refresh those digests on whatever cadence your team uses and re-run the pipeline after each bump.
- **BVT image** - **`opendatahub-tests-prepare`** resolves a versioned or `:latest` [`opendatahub-tests`](https://quay.io/repository/opendatahub/opendatahub-tests) image. **`bvt-health-checks`** runs **`uv run pytest`** where a cluster is available.
