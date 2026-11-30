#!/usr/bin/env python3
"""Fail the pipeline gate only on fatal outcomes, never on test content.

The PipelineRun must stay green while component tests ran, whatever their result:
failed or zero-passed component tests are shown as counts on the ``test-*`` TaskRuns
and as a red/yellow ``test-finalize`` node, but they do not red the PipelineRun.

Fatal (PipelineRun red):

- no component results at all (no components ran, or nothing was collected)
- unreadable component aggregate TEST_OUTPUT
- BVT preflight produced no runnable result (cluster/provisioning not usable, so
  the component tests never ran)

Not fatal (PipelineRun green, task-level colour only): partial failures, all tests
failed, zero passed, skipped-only gates.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from _bootstrap import ensure_rhoai_e2e_path

ensure_rhoai_e2e_path()

from runners.report.pipeline_test_outputs import (
  COMPONENT_AGGREGATE_GATE_KEY, collect_bvt_smoke_outputs,
  component_aggregate_requested)
from runners.report.pipelinerun_summary import (list_pipeline_test_outputs,
                                                namespace_from_env,
                                                pipeline_run_name_from_env)
from steps.check_test_output_gate import check_test_output_json
from steps.tekton_incluster import list_taskruns_in_cluster

def _workspace_gate_output_paths() -> tuple[str, str]:
    return (
        os.environ.get("SMOKE_TEST_OUTPUT_PATH", "").strip(),
        os.environ.get("BVT_TEST_OUTPUT_PATH", "").strip(),
    )


def _collect_gate_outputs(taskruns: list[dict[str, object]]) -> dict[str, str]:
    smoke_path, bvt_path = _workspace_gate_output_paths()
    return collect_bvt_smoke_outputs(
        taskruns,
        list_from_taskruns=list_pipeline_test_outputs,
        smoke_path=smoke_path,
        bvt_path=bvt_path,
    )


def _count(data: dict[str, object], *keys: str) -> int | None:
    """Read a count field; ``None`` means the payload is unusable."""
    for key in keys:
        if key in data:
            try:
                return int(data.get(key) or 0)
            except (TypeError, ValueError):
                return None
    return 0


def _check_component_aggregate_gate(raw: str) -> tuple[int, str]:
    """Red only when no component produced results; test content never reds the PLR."""
    if not raw:
        return 1, f"{COMPONENT_AGGREGATE_GATE_KEY}: TEST_OUTPUT missing (no components ran)"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return 1, f"component tests: TEST_OUTPUT unreadable ({exc})"
    if not isinstance(data, dict):
        return 1, "component tests: TEST_OUTPUT is not a JSON object"
    passed = _count(data, "successes", "passed")
    failed = _count(data, "failures")
    skipped = _count(data, "skipped")
    if passed is None or failed is None or skipped is None:
        return 1, "component tests: TEST_OUTPUT counts unreadable"
    if passed + failed + skipped <= 0:
        return 1, "component tests: no results collected (no components ran)"
    note = str(data.get("note", "")).strip()
    return 0, note or f"component tests ran ({passed} passed, {failed} failed)"


def _check_bvt_preflight_gate(raw: str) -> tuple[int, str]:
    """BVT red only when the preflight produced nothing runnable (cluster unusable)."""
    if not raw:
        return 1, "bvt: TEST_OUTPUT missing (cluster preflight produced no result)"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return 1, f"bvt: TEST_OUTPUT unreadable ({exc})"
    if not isinstance(data, dict):
        return 1, "bvt: TEST_OUTPUT is not a JSON object"
    return check_test_output_json(
        data,
        gate_label="BVT",
        allow_all_skipped_note_prefix="bvt:",
        strict=True,
    )


def main() -> int:
    test_gates_csv = os.environ.get("TEST_GATES", "").strip()
    gates = {part.strip().lower() for part in test_gates_csv.split(",") if part.strip()}
    check_component = component_aggregate_requested(test_gates_csv)
    check_bvt = "bvt" in gates
    if not check_bvt and not check_component:
        print("No bvt or component test gates in TEST_GATES; skipping pipeline test gate")
        return 0

    pr_name = pipeline_run_name_from_env(required=True)
    ns = namespace_from_env(required=True)
    list_errors: list[str] = []
    taskruns = list_taskruns_in_cluster(pr_name, ns, error_out=list_errors)
    if not taskruns and list_errors:
        print(f"WARN: {list_errors[0]}", file=sys.stderr)
    by_gate = _collect_gate_outputs(taskruns)
    failures: list[str] = []

    if check_bvt:
        ec, msg = _check_bvt_preflight_gate(by_gate.get("bvt", ""))
        if ec != 0:
            failures.append(msg)

    if check_component:
        ec, msg = _check_component_aggregate_gate(by_gate.get(COMPONENT_AGGREGATE_GATE_KEY, ""))
        if ec != 0:
            failures.append(msg)

    if failures:
        for line in failures:
            print(f"ERROR: {line}", file=sys.stderr)
        return 1

    print("Pipeline test gates passed (bvt / component TEST_OUTPUT acceptable)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
