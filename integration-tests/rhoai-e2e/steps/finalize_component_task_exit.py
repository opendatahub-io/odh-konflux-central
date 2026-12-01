#!/usr/bin/env python3
"""Rewrite component-test.exit and return Tekton-friendly exit after shell test steps.

Used by golang/playwright component images that cannot import rhoai-e2e during the run step.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from _bootstrap import ensure_rhoai_e2e_path

ensure_rhoai_e2e_path()

from steps.tekton_util import require_env
from suite.component_junit import junit_counts
from suite.component_task_exit import (component_exit_file_path,
                                       component_from_plan,
                                       resolve_component_exit_codes)
from suite.dsc_baseline import finalize_component_dsc_hygiene


def _component_test_output_published() -> bool:
    """True when summarize (or write-konflux-task-summary backfill) wrote TEST_OUTPUT."""
    raw = os.environ.get("TEST_OUTPUT_PATH", "").strip()
    if not raw or "$(" in raw:
        return False
    path = Path(raw)
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return False
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return False
    return isinstance(obj, dict) and str(obj.get("result", "")).strip()


def _test_output_reports_failure() -> bool:
    """True when TEST_OUTPUT has result FAILURE with at least one failure."""
    raw = os.environ.get("TEST_OUTPUT_PATH", "").strip()
    if not raw or "$(" in raw:
        return False
    path = Path(raw)
    if not path.is_file():
        return False
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    if not isinstance(obj, dict):
        return False
    result = str(obj.get("result", "")).strip().upper()
    failures = int(obj.get("failures", 0) or 0)
    return result == "FAILURE" and failures > 0


def _component_junit_counts(comp: dict[str, str], artifacts_dir: Path) -> dict[str, int] | None:
    prefix = comp.get("artifact_prefix", "").strip()
    if not prefix:
        return None
    return junit_counts(artifacts_dir / f"{prefix}.xml")


def main() -> int:
    artifacts_dir = Path(require_env("ARTIFACTS_DIR"))
    component_id = require_env("COMPONENT_ID")
    plan_path = Path(require_env("COMPONENT_TEST_PLAN_JSON"))
    exit_path = component_exit_file_path(artifacts_dir, component_id)
    raw_ec = 1  # missing marker => treat as failure until proven otherwise
    if exit_path.is_file():
        try:
            raw_ec = int(exit_path.read_text(encoding="ascii").strip())
        except ValueError:
            raw_ec = 1

    comp = component_from_plan(plan_path, component_id)
    if comp is None:
        print(f"WARN: {component_id} missing from plan; keeping run exit {raw_ec}", file=sys.stderr)
        return raw_ec

    strict_ec, tekton_ec = resolve_component_exit_codes(
        comp,
        raw_ec=raw_ec,
        artifacts_dir=artifacts_dir,
    )
    # Keep the step red only when TEST_OUTPUT reports failures but no JUnit exists, i.e.
    # nothing can be rendered as counts; otherwise exit 0 so Konflux shows the results.
    if (
        tekton_ec == 0
        and _test_output_reports_failure()
        and _component_junit_counts(comp, artifacts_dir) is None
    ):
        print(
            f"Component {component_id}: TEST_OUTPUT reports failures with no JUnit artifact; "
            "failing Tekton step (no results to render)",
            flush=True,
        )
        tekton_ec = 1
        strict_ec = max(strict_ec, 1)
    drifts = finalize_component_dsc_hygiene(component_id, artifacts_dir)
    if drifts:
        print(
            f"DSC drift attributed to {component_id}: {'; '.join(drifts)} \u2014 failing task",
            flush=True,
        )
        strict_ec = max(strict_ec, 1)
        tekton_ec = 1
    if component_id == "platform":
        try:
            from components.maas_billing.gateway import ensure_maas_gateway

            print(
                "Re-asserting MaaS gateway Authorino TLS annotation after platform tests...",
                flush=True,
            )
            ensure_maas_gateway()
        except Exception as exc:  # noqa: BLE001 - best-effort restore for later components
            print(
                f"WARN: post-platform MaaS gateway re-assert failed ({exc})",
                file=sys.stderr,
                flush=True,
            )
    exit_path.write_text(str(strict_ec), encoding="ascii")
    # Do not force a non-zero Tekton exit just because TEST_OUTPUT reports FAILURE.
    # Konflux UI derives the badge from TEST_OUTPUT only while the TaskRun condition is
    # Succeeded: FAILURE -> 'Test Failures' (red, with counts) rather than the literal
    # 'Failed' that hides the Results table. Redness for missing results or zero passed
    # tests comes from check-pipeline-test-gate inside test-finalize; partial failures
    # stay WARNING (yellow at task level).
    if _component_test_output_published():
        print(
            f"Component {component_id}: recorded exit {strict_ec} in component-test.exit; "
            f"Tekton finalize exit {tekton_ec} (TEST_OUTPUT already published)",
            flush=True,
        )
    return tekton_ec


if __name__ == "__main__":
    raise SystemExit(main())
