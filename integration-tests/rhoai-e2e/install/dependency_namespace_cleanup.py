"""Pre-delete dependency operator namespaces before cleanup.sh.

cleanup.sh deletes these and waits up to 120s each; openshift-kueue-operator,
openshift-keda and agent-sandbox-system consistently exhaust the timeout
(finalizers stuck on operator-owned resources), every run. The bulk force-delete
+ unblock path already used for leaked namespaces clears the same finalizers, so
the waits in cleanup.sh return fast and the run saves ~7-8 minutes.
"""

from __future__ import annotations

import os
import sys
import time

from install.dependency_operators import (
    _SETUP_DEPENDENCY_NAMESPACES,
    unblock_terminating_namespace,
)
from install.dsc_install import oc_run_nonfatal
from install.e2e_namespace_bulk_delete import list_cluster_namespace_names

_EXTRA_TARGETS: tuple[str, ...] = ("agent-sandbox-system",)
_TARGETS: tuple[str, ...] = _SETUP_DEPENDENCY_NAMESPACES + _EXTRA_TARGETS


def _cleanup_enabled() -> bool:
    raw = os.environ.get("CLEANUP_DEPENDENCY_NAMESPACES", "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _namespace_phase(name: str) -> str | None:
    listed = oc_run_nonfatal(
        ["get", "namespace", name, "-o", "jsonpath={.status.phase}"],
        check=False,
        capture_output=True,
        timeout=30,
    )
    if listed.returncode != 0:
        return None
    phase = (listed.stdout or "").strip()
    return phase or None


def cleanup_dependency_namespaces() -> None:
    """Force-delete dependency operator namespaces so cleanup.sh waits return fast."""
    if not _cleanup_enabled():
        print(
            "NOTE: skipping dependency namespace pre-cleanup (CLEANUP_DEPENDENCY_NAMESPACES=0)",
            flush=True,
        )
        return
    names = sorted({name for name in list_cluster_namespace_names(oc=oc_run_nonfatal) if name in _TARGETS})
    if not names:
        print("✓ No dependency operator namespaces present", flush=True)
        return
    preview = ", ".join(names[:5])
    if len(names) > 5:
        preview = f"{preview}, ..."
    print(
        f"Deleting {len(names)} dependency operator namespace(s) ({preview})",
        flush=True,
    )
    deleted = oc_run_nonfatal(
        ["delete", "namespace", *names, "--ignore-not-found", "--wait=false"],
        check=False,
        capture_output=True,
        timeout=180,
    )
    if deleted.returncode != 0:
        err = (deleted.stderr or deleted.stdout or "").strip()
        raise RuntimeError(
            f"Bulk delete of dependency namespaces failed (exit {deleted.returncode}): "
            f"{err or 'unknown error'}"
        )
    deadline = time.time() + 60
    pending = set(names)
    while pending and time.time() < deadline:
        still: set[str] = set()
        for name in sorted(pending):
            phase = _namespace_phase(name)
            if not phase or phase == "Terminating":
                continue
            still.add(name)
        pending = still
        if pending:
            time.sleep(3)
    for name in names:
        phase = _namespace_phase(name)
        if phase != "Terminating":
            continue
        try:
            unblock_terminating_namespace(name, oc=oc_run_nonfatal)
        except Exception as exc:
            print(
                f"WARN: could not unblock Terminating namespace {name}: {exc}",
                file=sys.stderr,
                flush=True,
            )
    print(f"✓ Initiated delete for {len(names)} dependency operator namespace(s)", flush=True)
