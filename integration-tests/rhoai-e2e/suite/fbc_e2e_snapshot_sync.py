"""Create override Snapshots on FBC fragment apps (digest dedup) for rhoai-e2e ITS."""

from __future__ import annotations

import json
from typing import Any, Callable, Protocol

from suite.constants import (
    LABEL_KONFLUX_APPLICATION,
    LABEL_KONFLUX_COMPONENT,
    LABEL_SNAPSHOT_TYPE,
    SNAPSHOT_TYPE_OVERRIDE,
    TRIGGER_TYPE_RH_NIGHTLY_AUTO,
)
from suite.rh_nightly_auto_trigger import (
    build_auto_trigger_snapshot_doc,
    build_override_snapshot_labels,
    decide_auto_trigger,
    last_triggered_state_key,
    load_last_triggered_state,
    record_auto_trigger_success,
    save_last_triggered_state,
)

FBC_E2E_SYNC_CLUSTER_ID = "fbc-e2e-sync"

FBC_SNAPSHOT_CONTEXT_OVERRIDE = "override"
FBC_SNAPSHOT_CONTEXT_COMPONENT = "component"
FBC_SNAPSHOT_CONTEXTS = (FBC_SNAPSHOT_CONTEXT_OVERRIDE, FBC_SNAPSHOT_CONTEXT_COMPONENT)


def parse_fbc_snapshot_context(raw: str) -> str:
    """Return ``override`` (default) or ``component`` for manually created Snapshots."""
    text = (raw or "").strip().lower()
    if not text:
        return FBC_SNAPSHOT_CONTEXT_OVERRIDE
    if text not in FBC_SNAPSHOT_CONTEXTS:
        known = ", ".join(FBC_SNAPSHOT_CONTEXTS)
        raise ValueError(f"unknown --sync-fbc-context {raw!r} (allowed: {known})")
    return text


def fbc_e2e_sync_state_cluster_id(
    namespace: str, snapshot_context: str = FBC_SNAPSHOT_CONTEXT_OVERRIDE
) -> str:
    """Dedupe partition per namespace and Snapshot context (override vs component)."""
    ns = (namespace or "").strip() or "default"
    context = parse_fbc_snapshot_context(snapshot_context)
    return f"{FBC_E2E_SYNC_CLUSTER_ID}:{ns}:{context}"


def _migrate_legacy_override_state(
    state: dict[str, Any], namespace: str, slices: list[str], context: str
) -> None:
    """Carry pre-context override dedupe records into the context-scoped key."""
    if context != FBC_SNAPSHOT_CONTEXT_OVERRIDE:
        return
    ns = (namespace or "").strip() or "default"
    scoped_id = fbc_e2e_sync_state_cluster_id(ns, context)
    for slice_key in slices:
        _app, component = FBC_E2E_SYNC_SLICES[slice_key]
        legacy_key = f"{FBC_E2E_SYNC_CLUSTER_ID}:{ns}:{component}"
        scoped_key = last_triggered_state_key(scoped_id, component)
        if scoped_key not in state and legacy_key in state:
            state[scoped_key] = state[legacy_key]


def is_fbc_e2e_override_snapshot(snap_obj: dict[str, Any]) -> bool:
    """True for manual Snapshots created by ``--sync-fbc-e2e-snapshots`` (not FBC builds)."""
    meta = snap_obj.get("metadata")
    if not isinstance(meta, dict):
        return False
    labels = meta.get("labels")
    if isinstance(labels, dict):
        snap_type = str(labels.get(LABEL_SNAPSHOT_TYPE) or "").strip().lower()
        if snap_type == SNAPSHOT_TYPE_OVERRIDE:
            return True
    for key in ("generateName", "name"):
        text = str(meta.get(key) or "").strip()
        if text.startswith("rhoai-e2e-fbc-"):
            return True
    return False

# OCP minor → (Konflux Application, FBC component name)
FBC_E2E_SYNC_SLICES: dict[str, tuple[str, str]] = {
    "420": ("rhoai-fbc-fragment-ocp-420", "rhoai-fbc-fragment-ocp-420"),
    "421": ("rhoai-fbc-fragment-ocp-421", "rhoai-fbc-fragment-ocp-421"),
    "422": ("rhoai-fbc-fragment-ocp-422", "rhoai-fbc-fragment-ocp-422"),
    "50": ("rhoai-fbc-fragment-ocp-50", "rhoai-fbc-fragment-ocp-50"),
}

DEFAULT_FBC_SYNC_SLICES = ("420", "421", "422")
# Override-context default: only the konflux-rhoai1 override ITS lives on ocp-50.
DEFAULT_FBC_OVERRIDE_SYNC_SLICES = ("50",)


class FbcImageResolver(Protocol):
    def latest_named_component_image_on_application(
        self,
        namespace: str,
        app_name: str,
        component_name: str,
        image_pattern: str,
        *,
        required_catalog_line: str = "",
        snapshot_walk: int = 0,
        exclude_snapshot: Callable[[dict[str, Any]], bool] | None = None,
    ) -> tuple[str, str, dict[str, Any] | None]: ...


def parse_fbc_sync_slices(
    raw: str, *, snapshot_context: str = FBC_SNAPSHOT_CONTEXT_OVERRIDE
) -> list[str]:
    text = (raw or "").strip()
    if not text:
        if parse_fbc_snapshot_context(snapshot_context) == FBC_SNAPSHOT_CONTEXT_OVERRIDE:
            return list(DEFAULT_FBC_OVERRIDE_SYNC_SLICES)
        return list(DEFAULT_FBC_SYNC_SLICES)
    out: list[str] = []
    for part in text.split(","):
        key = part.strip()
        if not key:
            continue
        if key not in FBC_E2E_SYNC_SLICES:
            known = ", ".join(sorted(FBC_E2E_SYNC_SLICES))
            raise ValueError(f"unknown --sync-fbc-slices entry {key!r} (allowed: {known})")
        if key not in out:
            out.append(key)
    if not out:
        raise ValueError(
            "--sync-fbc-slices must list at least one of "
            + ", ".join(sorted(FBC_E2E_SYNC_SLICES))
        )
    return out


def plan_fbc_e2e_snapshot_sync(
    *,
    resolver: FbcImageResolver,
    namespace: str,
    slices: list[str],
    state: dict[str, Any],
    min_rhoai: str,
    force: bool,
    snapshot_context: str = FBC_SNAPSHOT_CONTEXT_OVERRIDE,
) -> list[dict[str, Any]]:
    plans: list[dict[str, Any]] = []
    context = parse_fbc_snapshot_context(snapshot_context)
    _migrate_legacy_override_state(state, namespace, slices, context)
    for slice_key in slices:
        app, component = FBC_E2E_SYNC_SLICES[slice_key]
        _ts, image, snap_meta = resolver.latest_named_component_image_on_application(
            namespace,
            app,
            component,
            r"@sha256:",
            required_catalog_line="",
            snapshot_walk=80,
            exclude_snapshot=is_fbc_e2e_override_snapshot,
        )
        if not image:
            plans.append(
                {
                    "slice": slice_key,
                    "action": "fail",
                    "reason": f"no catalog image on application {app}",
                    "application": app,
                    "component": component,
                }
            )
            continue
        decision = decide_auto_trigger(
            cluster_id=fbc_e2e_sync_state_cluster_id(namespace, context),
            fbc_component=component,
            fbc_image=image,
            min_rhoai=min_rhoai,
            state=state,
        )
        action = decision.action
        reason = decision.reason
        if force and action == "skip" and "catalog digest unchanged" in reason:
            action = "trigger"
            reason = "forced (--force-sync-fbc)"
        plans.append(
            {
                "slice": slice_key,
                "action": action,
                "reason": reason,
                "application": app,
                "component": component,
                "image": image,
                "digest": decision.digest,
                "fbc_snapshot_meta": snap_meta,
            }
        )
    return plans


def build_fbc_snapshot_json(
    *,
    namespace: str,
    application: str,
    fbc_component: str,
    fbc_image: str,
    labels: dict[str, str],
    annotations: dict[str, str],
    git_url: str,
    git_revision: str,
    snapshot_context: str = FBC_SNAPSHOT_CONTEXT_OVERRIDE,
) -> str:
    """Build a gated sync Snapshot for ``override`` or ``component_<name>`` ITS contexts.

    ``component`` omits the override type label, so Integration Service derives
    ``component_<fbc_component>`` from ``spec.components`` and matches in-tree EPHC ITS.
    """
    context = parse_fbc_snapshot_context(snapshot_context)
    base_labels = dict(labels)
    if context == FBC_SNAPSHOT_CONTEXT_OVERRIDE:
        base_labels = build_override_snapshot_labels(
            application=application, fbc_component=fbc_component
        )
        base_labels.update(labels)
    else:
        base_labels.setdefault(LABEL_KONFLUX_APPLICATION, application)
        base_labels.setdefault(LABEL_KONFLUX_COMPONENT, fbc_component)
    doc = build_auto_trigger_snapshot_doc(
        namespace=namespace,
        application=application,
        fbc_component=fbc_component,
        fbc_image=fbc_image,
        generate_name=f"rhoai-e2e-fbc-{fbc_component.rsplit('-', 1)[-1]}-",
        git_url=git_url,
        git_revision=git_revision,
        labels=base_labels,
        annotations=annotations,
    )
    return json.dumps(doc)


def build_fbc_override_snapshot_json(
    *,
    namespace: str,
    application: str,
    fbc_component: str,
    fbc_image: str,
    labels: dict[str, str],
    annotations: dict[str, str],
    git_url: str,
    git_revision: str,
) -> str:
    return build_fbc_snapshot_json(
        namespace=namespace,
        application=application,
        fbc_component=fbc_component,
        fbc_image=fbc_image,
        labels=labels,
        annotations=annotations,
        git_url=git_url,
        git_revision=git_revision,
        snapshot_context=FBC_SNAPSHOT_CONTEXT_OVERRIDE,
    )


def apply_fbc_e2e_sync_plans(
    *,
    namespace: str,
    plans: list[dict[str, Any]],
    state: dict[str, Any],
    labels: dict[str, str],
    annotations: dict[str, str],
    git_url: str,
    git_revision: str,
    create_snapshot,
    dry_run: bool,
    snapshot_context: str = FBC_SNAPSHOT_CONTEXT_OVERRIDE,
) -> tuple[int, int]:
    """``create_snapshot`` is ``(namespace, json_body) -> snapshot_name``."""
    triggered = 0
    skipped = 0
    for plan in plans:
        action = plan.get("action")
        slice_key = plan.get("slice", "")
        app = str(plan.get("application", ""))
        component = str(plan.get("component", ""))
        if action != "trigger":
            skipped += 1
            print(f"SKIP ocp-{slice_key} ({app}): {plan.get('reason', '')}")
            continue
        image = str(plan.get("image", ""))
        body = build_fbc_snapshot_json(
            namespace=namespace,
            application=app,
            fbc_component=component,
            fbc_image=image,
            labels=labels,
            annotations=annotations,
            git_url=git_url,
            git_revision=git_revision,
            snapshot_context=snapshot_context,
        )
        if dry_run:
            print(
                f"DRY-RUN would create {snapshot_context} Snapshot on {app} ({image[:48]}…)"
            )
            triggered += 1
            continue
        snap_name = create_snapshot(namespace, body)
        record_auto_trigger_success(
            cluster_id=fbc_e2e_sync_state_cluster_id(namespace, snapshot_context),
            fbc_component=component,
            fbc_image=image,
            snapshot_name=snap_name,
            state=state,
        )
        triggered += 1
        print(f"Created Snapshot {snap_name} on {app} (ocp-{slice_key})")
    if not dry_run and triggered:
        save_last_triggered_state(state)
    return triggered, skipped


def fbc_sync_exit_code(plans: list[dict[str, Any]], *, triggered: int) -> int:
    """0 = success (triggers or digest-only skips); 1 = resolver/create failure or empty run."""
    if any(p.get("action") == "fail" for p in plans):
        return 1
    if triggered > 0:
        return 0
    if plans and all(p.get("action") == "skip" for p in plans):
        return 0
    return 1


def default_fbc_sync_annotations(*, trigger_command: str) -> dict[str, str]:
    ann: dict[str, str] = {"rhoai-e2e.trigger-type": TRIGGER_TYPE_RH_NIGHTLY_AUTO}
    if trigger_command.strip():
        ann["rhoai-e2e.trigger-command"] = trigger_command.strip()
    return ann
