"""Tests for the pipeline test gate severity model.

The PipelineRun stays green while component tests ran, whatever their result:

green: the gate is 0 (tests passed, some failed, or all failed / zero passed)
red (fatal only): no component results at all (no components ran),
missing/unreadable aggregate TEST_OUTPUT, or a BVT preflight with no runnable result.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runners.report import check_pipeline_test_gate as gate_mod
from suite.constants import DEFAULT_APP, DEFAULT_NAMESPACE  # noqa: F401


class CheckPipelineTestGateTest(unittest.TestCase):
    def _run_gate(
        self,
        *,
        tmp: str,
        test_gates: str,
        bvt_json: str = "",
        smoke_json: str = "",
        artifacts: Path | None = None,
    ) -> int:
        smoke_path = Path(tmp) / "smoke.json"
        if smoke_json:
            smoke_path.write_text(smoke_json, encoding="utf-8")
        env = {
            "TEST_GATES": test_gates,
            "PIPELINE_RUN_NAME": "pr-1",
            "NAMESPACE": DEFAULT_NAMESPACE,
            "SMOKE_TEST_OUTPUT_PATH": str(smoke_path),
        }
        if artifacts is not None:
            env["ARTIFACTS_DIR"] = str(artifacts)
        with patch.dict(os.environ, env, clear=False):
            with patch.object(
                gate_mod, "list_taskruns_in_cluster", return_value=[{"metadata": {"name": "tr"}}]
            ):
                with patch.object(
                    gate_mod,
                    "list_pipeline_test_outputs",
                    return_value=[("bvt", bvt_json)] if bvt_json else [],
                ):
                    return gate_mod.main()

    # --- yellow: failed tests never fail the gate -------------------------

    def test_component_partial_failure_passes_gate_as_warning(self) -> None:
        """2 passed / 1 failed is yellow at task level; the pipeline gate stays green."""
        smoke_json = json.dumps(
            {
                "result": "WARNING",
                "successes": 2,
                "failures": 1,
                "skipped": 0,
                "note": "smoke: 2 passed, 1 failed",
            }
        )
        bvt_json = json.dumps(
            {
                "result": "SUCCESS",
                "successes": 5,
                "failures": 0,
                "skipped": 0,
                "note": "bvt: 5 passed",
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._run_gate(
                    tmp=tmp, test_gates="bvt,smoke", bvt_json=bvt_json, smoke_json=smoke_json
                ),
                0,
            )

    def test_component_warning_aggregate_passes(self) -> None:
        smoke_json = json.dumps(
            {
                "result": "WARNING",
                "successes": 85,
                "failures": 15,
                "skipped": 0,
                "note": "smoke: 85 passed, 15 failed",
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._run_gate(tmp=tmp, test_gates="smoke", smoke_json=smoke_json), 0
            )

    def test_tier1_only_uses_component_aggregate_sidecar(self) -> None:
        """tier1 has no separate sidecar; the gate reads the shared component aggregate."""
        component_json = json.dumps(
            {
                "result": "WARNING",
                "successes": 85,
                "failures": 15,
                "skipped": 0,
                "note": "component: 85 passed, 15 failed",
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._run_gate(tmp=tmp, test_gates="tier1", smoke_json=component_json), 0
            )

    def test_all_failed_component_aggregate_stays_green(self) -> None:
        """Every test failed: red at task level, but the PipelineRun stays green."""
        smoke_json = json.dumps(
            {"result": "FAILURE", "successes": 0, "failures": 7, "skipped": 0,
             "note": "smoke: 0 passed, 7 failed"}
        )
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._run_gate(tmp=tmp, test_gates="smoke", smoke_json=smoke_json), 0
            )

    # --- red: fatal outcomes ---------------------------------------------

    def test_no_component_results_fails_gate(self) -> None:
        """A zero-total aggregate means no components ran: that is fatal."""
        smoke_json = json.dumps(
            {"result": "FAILURE", "successes": 0, "failures": 0, "skipped": 0,
             "note": "smoke: no results"}
        )
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._run_gate(tmp=tmp, test_gates="smoke", smoke_json=smoke_json), 1
            )

    def test_missing_component_test_output_fails_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._run_gate(tmp=tmp, test_gates="smoke"), 1)

    def test_unreadable_component_test_output_fails_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._run_gate(tmp=tmp, test_gates="smoke", smoke_json="{not json"), 1
            )

    def test_missing_bvt_test_output_fails_gate(self) -> None:
        bvt_success = json.dumps(
            {"result": "SUCCESS", "successes": 5, "failures": 0, "skipped": 0}
        )
        with tempfile.TemporaryDirectory() as tmp:
            # BVT requested but only an empty bvt payload is available from taskruns.
            self.assertEqual(
                self._run_gate(tmp=tmp, test_gates="bvt", bvt_json=bvt_success), 0
            )
            self.assertEqual(self._run_gate(tmp=tmp, test_gates="bvt", bvt_json=""), 1)

    def test_zero_passed_bvt_test_output_fails_gate(self) -> None:
        bvt_json = json.dumps(
            {"result": "FAILURE", "successes": 0, "failures": 1, "skipped": 0,
             "note": "bvt: cluster precheck failed"}
        )
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._run_gate(tmp=tmp, test_gates="bvt", bvt_json=bvt_json), 1
            )

    def test_bvt_partial_failure_passes_gate_as_warning(self) -> None:
        """1 passed / 1 failed BVT operator precheck is yellow, not pipeline red."""
        bvt_json = json.dumps(
            {"result": "WARNING", "successes": 1, "failures": 1, "skipped": 0,
             "note": "bvt: 1 passed, 1 failed"}
        )
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._run_gate(tmp=tmp, test_gates="bvt", bvt_json=bvt_json), 0
            )


if __name__ == "__main__":
    raise SystemExit(unittest.main())
