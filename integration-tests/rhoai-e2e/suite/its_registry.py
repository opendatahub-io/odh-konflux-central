"""Resolve in-tree IntegrationTestScenario manifests by metadata.name or repo path."""

from __future__ import annotations

import re
from pathlib import Path

from suite.constants import (
    E2E_EPHC_OCP420_CORE,
    E2E_EPHC_OCP421,
    E2E_EPHC_OCP422_MLOPS_TAIL,
    E2E_EPHC_OCP50,
    E2E_KONFLUX_RHOAI1_OCP422,
)
from suite.errors import AppError

_K8S_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")

_ITS_RUN_ITS_SNAPSHOT_BY_NAME: dict[str, str] = {
    E2E_KONFLUX_RHOAI1_OCP422: "config/test-snapshot-rh-nightly.yaml",
}

# metadata.name -> Konflux Application when ``--konflux-app`` differs from DEFAULT_APP
_ITS_DEFAULT_KONFLUX_APP_BY_NAME: dict[str, str] = {
    E2E_EPHC_OCP420_CORE: "rhoai-fbc-fragment-ocp-420",
    E2E_EPHC_OCP421: "rhoai-fbc-fragment-ocp-421",
    E2E_EPHC_OCP422_MLOPS_TAIL: "rhoai-fbc-fragment-ocp-422",
    E2E_EPHC_OCP50: "rhoai-fbc-fragment-ocp-50",
    E2E_KONFLUX_RHOAI1_OCP422: "rhoai-fbc-fragment-ocp-422",
}


def validate_integration_test_scenario_name(name: str) -> str:
    text = (name or "").strip()
    if not text:
        raise AppError("IntegrationTestScenario name must be non-empty.", 2)
    if not _K8S_NAME_RE.fullmatch(text):
        raise AppError(
            f"Invalid IntegrationTestScenario name {text!r}; use a valid Kubernetes resource name.",
            2,
        )
    return text


def looks_like_its_manifest_path(ref: str) -> bool:
    """True when *ref* is a manifest path, not a bare metadata.name."""
    text = (ref or "").strip()
    return bool(text) and ("/" in text or text.endswith((".yaml", ".yml")))


def konflux_repo_root(rhoai_e2e_root: Path) -> Path:
    """Repository root (parent of ``integration-tests/``)."""
    return rhoai_e2e_root.resolve().parent.parent


def integration_test_scenario_name_from_manifest(manifest_path: Path) -> str:
    """Return ``metadata.name`` from an IntegrationTestScenario manifest."""
    doc = _load_manifest_doc(manifest_path)
    if doc.get("kind") != "IntegrationTestScenario":
        raise AppError(
            f"ITS manifest {manifest_path} kind must be IntegrationTestScenario "
            f"(got {doc.get('kind')!r}).",
            2,
        )
    meta = doc.get("metadata")
    if not isinstance(meta, dict):
        raise AppError(f"ITS manifest {manifest_path} is missing metadata.", 2)
    name = str(meta.get("name", "")).strip()
    if not name:
        raise AppError(f"ITS manifest {manifest_path} is missing metadata.name.", 2)
    return validate_integration_test_scenario_name(name)


def _resolve_manifest_candidate(
    candidate: Path,
    *,
    repo_root: Path,
    ref: str,
    require_under_repo: bool,
) -> Path | None:
    """Return *candidate* when it exists; optionally require resolution under *repo_root*."""
    resolved = candidate.expanduser().resolve()
    if require_under_repo:
        try:
            resolved.relative_to(repo_root)
        except ValueError as exc:
            raise AppError(
                f"ITS manifest path must stay under repository root: {ref!r}",
                2,
            ) from exc
    return resolved if resolved.is_file() else None


def _explicit_manifest_path_ref(ref: str) -> bool:
    """True when *ref* is an explicit filesystem path, not a short rhoai-e2e anchor."""
    text = (ref or "").strip()
    if not text:
        return False
    if Path(text).expanduser().is_absolute():
        return True
    if text.startswith(("./", "../")):
        return True
    return "integration-tests/" in text.replace("\\", "/")


def _its_manifest_path_candidates(rhoai_e2e_root: Path, ref: str) -> list[tuple[Path, bool]]:
    """Return (candidate, require_under_repo) in search order."""
    text = (ref or "").strip()
    raw = Path(text).expanduser()
    if raw.is_absolute():
        return [(raw, False)]
    if _explicit_manifest_path_ref(text):
        return [(Path.cwd() / text, False)]
    repo_root = konflux_repo_root(rhoai_e2e_root)
    return [
        (Path.cwd() / text, False),
        (rhoai_e2e_root / text, True),
        (repo_root / text, True),
    ]


def resolve_integration_test_scenario_manifest_path(rhoai_e2e_root: Path, ref: str) -> Path:
    """Resolve *ref* to an on-disk ITS manifest.

    Accepted forms:
    - ``metadata.name`` (indexed under ``tekton/its/``)
    - path relative to the current working directory (``./…``, ``../…``, or
      ``integration-tests/rhoai-e2e/…`` from the repository root)
    - path relative to the rhoai-e2e tree (e.g. ``tekton/its/foo.yaml``)
    - absolute path to an existing manifest file

    Explicit filesystem paths do not fall back to rhoai-e2e/repo anchors.
    """
    text = (ref or "").strip()
    if not text:
        raise AppError("IntegrationTestScenario reference must be non-empty.", 2)
    if looks_like_its_manifest_path(text):
        repo_root = konflux_repo_root(rhoai_e2e_root)
        tried: list[str] = []
        for candidate, require_under_repo in _its_manifest_path_candidates(rhoai_e2e_root, text):
            tried.append(str(candidate.expanduser().resolve()))
            if path := _resolve_manifest_candidate(
                candidate,
                repo_root=repo_root,
                ref=text,
                require_under_repo=require_under_repo,
            ):
                return path
        raise AppError(
            f"ITS manifest not found for path {text!r}. Tried: {', '.join(tried)}",
            2,
        )
    return resolve_integration_test_scenario_manifest(rhoai_e2e_root, text)


def resolve_integration_test_scenario_ref(rhoai_e2e_root: Path, ref: str) -> tuple[Path, str]:
    """Return (manifest path, metadata.name) for an ITS name or manifest path."""
    manifest = resolve_integration_test_scenario_manifest_path(rhoai_e2e_root, ref)
    return manifest, integration_test_scenario_name_from_manifest(manifest)


def _its_dir(rhoai_e2e_root: Path) -> Path:
    return rhoai_e2e_root / "tekton" / "its"


def _load_manifest_docs(path: Path) -> list[dict]:
    try:
        import yaml
    except ImportError as exc:
        raise AppError("PyYAML is required to read ITS manifests.", 1) from exc
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AppError(f"Cannot read ITS manifest {path}: {exc}", 1) from exc
    try:
        docs = list(yaml.safe_load_all(raw))
    except yaml.YAMLError as exc:
        raise AppError(f"Invalid YAML in ITS manifest {path}: {exc}", 1) from exc
    out: list[dict] = []
    for doc in docs:
        if isinstance(doc, dict):
            out.append(doc)
    return out


def _load_manifest_doc(path: Path) -> dict:
    for doc in _load_manifest_docs(path):
        if doc.get("kind") == "IntegrationTestScenario":
            return doc
    raise AppError(
        f"ITS manifest {path} has no IntegrationTestScenario document.",
        1,
    )


def load_colocated_pipelinerun_shell(path: Path) -> dict:
    """Return document 1 (PipelineRun shell) from a colocated ITS manifest."""
    for doc in _load_manifest_docs(path):
        if doc.get("kind") == "PipelineRun":
            return doc
    raise AppError(f"ITS manifest {path} has no PipelineRun shell document.", 1)


def pipelinerun_shell_git_pipeline_path(shell: dict) -> str:
    """Return ``pipelineRef.params.pathInRepo`` from a colocated PipelineRun shell document."""
    if shell.get("kind") != "PipelineRun":
        return ""
    spec = shell.get("spec")
    if not isinstance(spec, dict):
        return ""
    pipeline_ref = spec.get("pipelineRef")
    if not isinstance(pipeline_ref, dict):
        return ""
    params = pipeline_ref.get("params")
    if not isinstance(params, list):
        return ""
    for param in params:
        if isinstance(param, dict) and param.get("name") == "pathInRepo":
            return str(param.get("value", "")).strip().lstrip("/")
    return ""


def load_colocated_pipelinerun_shell_from_text(raw_yaml: str) -> dict:
    """Parse colocated manifest text and return the PipelineRun shell document."""
    try:
        import yaml
    except ImportError as exc:
        raise AppError("PyYAML is required to read ITS manifests.", 1) from exc
    try:
        docs = list(yaml.safe_load_all(raw_yaml))
    except yaml.YAMLError as exc:
        raise AppError(f"Invalid YAML in colocated ITS manifest: {exc}", 1) from exc
    for doc in docs:
        if isinstance(doc, dict) and doc.get("kind") == "PipelineRun":
            return doc
    raise AppError("Colocated ITS manifest has no PipelineRun shell document.", 1)


def write_integration_test_scenario_apply_manifest(*, source: Path, dest: Path) -> None:
    """Write only the IntegrationTestScenario doc for ``oc apply`` (skip colocated PipelineRun shell)."""
    import yaml

    doc = _load_manifest_doc(source)
    dest.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


def integration_test_scenario_default_konflux_app(name: str) -> str:
    """Return the Konflux Application for ``--enable-its NAME`` when not testops-playpen."""
    validated = validate_integration_test_scenario_name(name)
    return _ITS_DEFAULT_KONFLUX_APP_BY_NAME.get(validated, "")


def integration_test_scenario_application(manifest_path: Path) -> str:
    doc = _load_manifest_doc(manifest_path)
    spec = doc.get("spec")
    if not isinstance(spec, dict):
        return ""
    return str(spec.get("application", "")).strip()


def its_manifest_param(manifest_path: Path, param_name: str) -> str:
    """Read one ``spec.params`` value from an ITS manifest file."""
    doc = _load_manifest_doc(manifest_path)
    spec = doc.get("spec")
    if not isinstance(spec, dict):
        return ""
    params = spec.get("params")
    if not isinstance(params, list):
        return ""
    for item in params:
        if isinstance(item, dict) and item.get("name") == param_name:
            return str(item.get("value", "")).strip()
    return ""


def list_integration_test_scenario_manifests(rhoai_e2e_root: Path) -> dict[str, Path]:
    """Map metadata.name -> manifest path for all YAML files under tekton/its/."""
    out: dict[str, Path] = {}
    its_dir = _its_dir(rhoai_e2e_root)
    if not its_dir.is_dir():
        return out
    for path in sorted(its_dir.glob("its-*.yaml")):
        doc = _load_manifest_doc(path)
        if doc.get("kind") != "IntegrationTestScenario":
            continue
        meta = doc.get("metadata")
        if not isinstance(meta, dict):
            continue
        name = str(meta.get("name", "")).strip()
        if name:
            out[name] = path
    return out


def resolve_integration_test_scenario_manifest(rhoai_e2e_root: Path, name: str) -> Path:
    """Return manifest path for a known ITS name; raise AppError when missing."""
    validated = validate_integration_test_scenario_name(name)
    its_dir = _its_dir(rhoai_e2e_root)
    indexed = list_integration_test_scenario_manifests(rhoai_e2e_root)
    path = indexed.get(validated)
    if path is not None:
        return path
    known = ", ".join(sorted(indexed)) or "(none)"
    raise AppError(
        f"No in-tree ITS manifest for {validated!r} under {its_dir}. Known names: {known}",
        2,
    )


def format_known_integration_test_scenario_names(rhoai_e2e_root: Path) -> str:
    return ", ".join(sorted(list_integration_test_scenario_manifests(rhoai_e2e_root)))


def resolve_integration_test_scenario_run_its_snapshot(
    rhoai_e2e_root: Path, name: str
) -> Path | None:
    """Return Snapshot manifest for ``--run-its`` offline FBC fallback, or None."""
    validated = validate_integration_test_scenario_name(name)
    rel = _ITS_RUN_ITS_SNAPSHOT_BY_NAME.get(validated)
    if not rel:
        return None
    path = rhoai_e2e_root / rel
    if not path.is_file():
        raise AppError(f"--run-its snapshot file missing: {path}", 1)
    return path
