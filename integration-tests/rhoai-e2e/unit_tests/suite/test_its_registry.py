"""Tests for ITS manifest registry (no cluster)."""

from __future__ import annotations

from suite.constants import (
    DEFAULT_APP,
    DEFAULT_KONFLUX_RHOAI1_PIPELINE_TIMEOUT,
    DEFAULT_NAMESPACE,
    DEFAULT_RHOAI_E2E_PIPELINE_TIMEOUT,
    E2E_EPHC_OCP420_CORE,
    E2E_EPHC_OCP421,
    E2E_KONFLUX_RHOAI1_OCP422,
    ITS_PARAM_PIPELINE_TIMEOUT,
    ITS_PARAM_PIPELINERUN_GENERATE_PREFIX,
)
from suite.its_manifest_paths import (
    integration_test_scenario_generate_prefix,
    integration_test_scenario_pipelinerun_wrapper_path,
)
from pathlib import Path

import pytest

from suite.errors import AppError
from suite.its_registry import (
    integration_test_scenario_application,
    integration_test_scenario_default_konflux_app,
    list_integration_test_scenario_manifests,
    load_colocated_pipelinerun_shell,
    looks_like_its_manifest_path,
    _load_manifest_doc,
    resolve_integration_test_scenario_manifest,
    resolve_integration_test_scenario_manifest_path,
    resolve_integration_test_scenario_ref,
    resolve_integration_test_scenario_run_its_snapshot,
    validate_integration_test_scenario_name,
    its_manifest_param,
)

_ROOT = Path(__file__).resolve().parents[2]
_EPHC_OCP422_REL = (
    "integration-tests/rhoai-e2e/tekton/its/"
    "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"
)
_EPHC_OCP422_SHORT = (
    "tekton/its/its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"
)
_EPHC_OCP422_NAME = "e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi"


def test_validate_integration_test_scenario_name_ok() -> None:
    assert validate_integration_test_scenario_name("e2e-ephc-ocp420-wb-mr-msrv-mrt-maas") == (
        "e2e-ephc-ocp420-wb-mr-msrv-mrt-maas"
    )


def test_validate_integration_test_scenario_name_rejects_empty() -> None:
    with pytest.raises(AppError, match="non-empty"):
        validate_integration_test_scenario_name("  ")


def test_looks_like_its_manifest_path() -> None:
    assert looks_like_its_manifest_path(_EPHC_OCP422_REL)
    assert looks_like_its_manifest_path(_EPHC_OCP422_SHORT)
    assert not looks_like_its_manifest_path(_EPHC_OCP422_NAME)


def test_resolve_ephc_manifest_slice_b() -> None:
    path = resolve_integration_test_scenario_manifest(_ROOT, "e2e-ephc-ocp421-dcy-plat")
    assert path.name == "its-e2e-ephc-ocp421-dcy-plat.yaml"
    assert integration_test_scenario_application(path) == "rhoai-fbc-fragment-ocp-421"


def test_resolve_ephc_ocp422_manifest() -> None:
    path = resolve_integration_test_scenario_manifest(_ROOT, _EPHC_OCP422_NAME)
    assert path.name == "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"
    assert integration_test_scenario_application(path) == "rhoai-fbc-fragment-ocp-422"
    from suite.its_registry import its_manifest_param

    cluster = its_manifest_param(path, "CLUSTER_SOURCE")
    assert cluster == "EPHC"
    assert "kuberay" in its_manifest_param(path, "COMPONENTS").split(",")


def test_resolve_manifest_path_repo_relative(monkeypatch: pytest.MonkeyPatch) -> None:
    repo_root = _ROOT.resolve().parent.parent
    monkeypatch.chdir(repo_root)
    path = resolve_integration_test_scenario_manifest_path(_ROOT, _EPHC_OCP422_REL)
    assert path.name == "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"


def test_resolve_manifest_path_explicit_wrong_cwd_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(_ROOT)
    with pytest.raises(AppError, match="ITS manifest not found"):
        resolve_integration_test_scenario_manifest_path(
            _ROOT,
            "./integration-tests/rhoai-e2e/tekton/its/its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml",
        )


def test_resolve_manifest_path_rhoai_e2e_relative() -> None:
    path = resolve_integration_test_scenario_manifest_path(_ROOT, _EPHC_OCP422_SHORT)
    assert path.name == "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"


def test_resolve_ref_from_path_returns_metadata_name() -> None:
    manifest, name = resolve_integration_test_scenario_ref(_ROOT, _EPHC_OCP422_SHORT)
    assert manifest.name == "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"
    assert name == _EPHC_OCP422_NAME


def test_resolve_manifest_path_rejects_missing_file() -> None:
    with pytest.raises(AppError, match="ITS manifest not found"):
        resolve_integration_test_scenario_manifest_path(
            _ROOT,
            "integration-tests/rhoai-e2e/tekton/its/does-not-exist.yaml",
        )


def test_ephc_default_konflux_app_by_fbc_line() -> None:
    assert (
        integration_test_scenario_default_konflux_app(_EPHC_OCP422_NAME)
        == "rhoai-fbc-fragment-ocp-422"
    )
    assert integration_test_scenario_default_konflux_app("e2e-ephc-ocp420-wb-mr-msrv-mrt-maas") == (
        "rhoai-fbc-fragment-ocp-420"
    )


def test_resolve_run_its_snapshot_konflux_rhoai1() -> None:
    path = resolve_integration_test_scenario_run_its_snapshot(_ROOT, "e2e-konflux-rhoai1-ocp422")
    assert path is not None
    assert path.name == "test-snapshot-rh-nightly.yaml"


def test_resolve_run_its_snapshot_ephc_returns_none() -> None:
    assert resolve_integration_test_scenario_run_its_snapshot(_ROOT, _EPHC_OCP422_NAME) is None


def test_its_manifest_param_reads_product() -> None:
    path = _ROOT / "tekton" / "its" / "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"
    from suite.its_registry import its_manifest_param

    assert its_manifest_param(path, "PRODUCT") == "rhoai"


def test_resolve_manifest_path_absolute_under_repo() -> None:
    abs_path = _ROOT / "tekton" / "its" / "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"
    path = resolve_integration_test_scenario_manifest_path(_ROOT, str(abs_path))
    assert path == abs_path.resolve()


def test_resolve_manifest_path_cwd_relative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = _ROOT / "tekton" / "its" / "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"
    copy = tmp_path / "my-its.yaml"
    copy.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    path = resolve_integration_test_scenario_manifest_path(_ROOT, "my-its.yaml")
    assert path == copy.resolve()


def test_resolve_manifest_path_absolute_outside_repo(tmp_path: Path) -> None:
    source = _ROOT / "tekton" / "its" / "its-e2e-ephc-ocp422-aip-ray-mlf-ogx-ais-tr-sprk-cf-llam-dsw-wbi.yaml"
    copy = tmp_path / "its-copy.yaml"
    copy.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    path = resolve_integration_test_scenario_manifest_path(_ROOT, str(copy))
    assert path == copy.resolve()


def test_resolve_manifest_path_absolute_missing_fails_fast() -> None:
    with pytest.raises(AppError, match="ITS manifest not found"):
        resolve_integration_test_scenario_manifest_path(_ROOT, "/no/such/its-manifest.yaml")


def test_resolve_manifest_path_rejects_escape() -> None:
    with pytest.raises(AppError, match="stay under repository root"):
        resolve_integration_test_scenario_manifest_path(
            _ROOT,
            "tekton/its/../../../../../etc/passwd",
        )


def test_resolve_unknown_manifest() -> None:
    with pytest.raises(AppError, match="No in-tree ITS manifest"):
        resolve_integration_test_scenario_manifest(_ROOT, "does-not-exist")


def test_list_manifests_includes_ephc_slice_its() -> None:
    names = list_integration_test_scenario_manifests(_ROOT)
    assert "e2e-ephc-ocp420-wb-mr-msrv-mrt-maas" in names
    assert _EPHC_OCP422_NAME in names
    assert "e2e-ephc-ocp421-dcy-plat" in names
    assert "e2e-konflux-rhoai1-ocp422" in names
    assert "rhoai-e2e-ephc-ocp420" not in names
    assert "rhoai-e2e-ephc-ocp422-a" not in names
    assert "rhoai-e2e-ephc-ocp422-b" not in names


def test_resolve_ephc_fbc_slice_a_on_420_b_on_421() -> None:
    from suite.its_registry import its_manifest_param

    path_core = resolve_integration_test_scenario_manifest(_ROOT, "e2e-ephc-ocp420-wb-mr-msrv-mrt-maas")
    path_mlop_tail = resolve_integration_test_scenario_manifest(_ROOT, _EPHC_OCP422_NAME)
    path_b = resolve_integration_test_scenario_manifest(_ROOT, "e2e-ephc-ocp421-dcy-plat")
    assert integration_test_scenario_application(path_core) == "rhoai-fbc-fragment-ocp-420"
    assert integration_test_scenario_application(path_mlop_tail) == "rhoai-fbc-fragment-ocp-422"
    assert integration_test_scenario_application(path_b) == "rhoai-fbc-fragment-ocp-421"
    core_comps = set(its_manifest_param(path_core, "COMPONENTS").split(","))
    mlops_comps = set(its_manifest_param(path_mlop_tail, "COMPONENTS").split(","))
    tail_comps = {"workbench_images"}
    assert core_comps == {
        "workbenches",
        "model_registry",
        "model_server",
        "model_runtime",
        "maas_billing",
    }
    assert tail_comps <= mlops_comps
    assert mlops_comps == {
        "ai_pipelines",
        "kuberay",
        "mlflow",
        "ogx",
        "ai_safety_evalhub",
        "ai_safety_guardrails",
        "ai_safety_lmeval",
        "ai_safety_trustyai_operator",
        "ai_safety_trustyai_service",
        "trainer",
        "spark_operator",
        "codeflare_sdk",
        "workbench_images",
        "ai_gateway",
        "feast",
        "mcp_lifecycle_operator",
        "agent_ops",
        "rhai_db_operator",
    }
    assert "dashboard_cypress" not in core_comps | mlops_comps
    assert its_manifest_param(path_b, "COMPONENTS") == "dashboard_cypress,platform"
    assert integration_test_scenario_default_konflux_app("e2e-ephc-ocp420-wb-mr-msrv-mrt-maas") == (
        "rhoai-fbc-fragment-ocp-420"
    )
    assert integration_test_scenario_default_konflux_app("e2e-ephc-ocp421-dcy-plat") == (
        "rhoai-fbc-fragment-ocp-421"
    )
    assert integration_test_scenario_default_konflux_app(_EPHC_OCP422_NAME) == (
        "rhoai-fbc-fragment-ocp-422"
    )
    assert integration_test_scenario_default_konflux_app("e2e-ephc-ocp50-msrv-mrt-aip-ais") == (
        "rhoai-fbc-fragment-ocp-50"
    )


def test_its_colocated_pipelinerun_shell_matches_prefix_param() -> None:
    manifests = list_integration_test_scenario_manifests(_ROOT)
    for name, manifest in manifests.items():
        expected = integration_test_scenario_generate_prefix(name)
        prefix = its_manifest_param(manifest, ITS_PARAM_PIPELINERUN_GENERATE_PREFIX)
        assert prefix == expected, name
        shell = load_colocated_pipelinerun_shell(manifest)
        assert shell["metadata"]["generateName"] == expected, name
        timeout = its_manifest_param(manifest, ITS_PARAM_PIPELINE_TIMEOUT)
        assert shell["spec"]["timeouts"]["pipeline"] == timeout, name
        assert len(expected) <= 58, name


def test_all_its_enable_fbc_structural() -> None:
    manifests = list_integration_test_scenario_manifests(_ROOT)
    assert manifests
    for name, manifest in manifests.items():
        assert its_manifest_param(manifest, "FBC_STRUCTURAL") == "true", name


def test_its_manifests_point_at_pipelinerun_wrapper() -> None:
    manifests = list_integration_test_scenario_manifests(_ROOT)
    assert manifests
    for name, manifest in manifests.items():
        doc = _load_manifest_doc(manifest)
        resolver = (doc.get("spec") or {}).get("resolverRef") or {}
        params = {p["name"]: p["value"] for p in (resolver.get("params") or []) if isinstance(p, dict)}
        expected = integration_test_scenario_pipelinerun_wrapper_path(name)
        assert params.get("pathInRepo") == expected, name


@pytest.mark.parametrize(
    ("its_name", "expected_timeout"),
    [
        (E2E_EPHC_OCP420_CORE, DEFAULT_RHOAI_E2E_PIPELINE_TIMEOUT),
        (E2E_EPHC_OCP421, DEFAULT_RHOAI_E2E_PIPELINE_TIMEOUT),
        (_EPHC_OCP422_NAME, DEFAULT_RHOAI_E2E_PIPELINE_TIMEOUT),
        (E2E_KONFLUX_RHOAI1_OCP422, DEFAULT_KONFLUX_RHOAI1_PIPELINE_TIMEOUT),
    ],
)
def test_its_wrapper_params(its_name: str, expected_timeout: str) -> None:
    manifest = resolve_integration_test_scenario_manifest(_ROOT, its_name)
    expected_prefix = integration_test_scenario_generate_prefix(its_name)
    assert its_manifest_param(manifest, ITS_PARAM_PIPELINERUN_GENERATE_PREFIX) == expected_prefix
    assert its_manifest_param(manifest, ITS_PARAM_PIPELINE_TIMEOUT) == expected_timeout

