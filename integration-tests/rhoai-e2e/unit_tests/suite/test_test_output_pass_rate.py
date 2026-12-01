"""Tests for the TEST_OUTPUT severity model (green / yellow / red)."""

from __future__ import annotations

import json
import unittest

from runners.report.pipeline_test_outputs import apply_test_finalize_display_result
from suite.test_output_pass_rate import classify_by_counts, gate_pass_rate


class TestOutputSeverityTest(unittest.TestCase):
    def test_gate_pass_rate_ignores_skips(self) -> None:
        self.assertAlmostEqual(gate_pass_rate(passed=900, failed=0, skipped=100), 1.0)
        self.assertAlmostEqual(gate_pass_rate(passed=90, failed=10, skipped=100), 0.9)

    def test_classify_skip_only_is_failure(self) -> None:
        self.assertEqual(classify_by_counts(passed=0, failed=0, skipped=50), "FAILURE")

    def test_classify_success_when_no_failures(self) -> None:
        self.assertEqual(classify_by_counts(passed=100, failed=0, skipped=200), "SUCCESS")
        self.assertEqual(classify_by_counts(passed=1, failed=0, skipped=0), "SUCCESS")

    def test_single_failure_is_warning_not_failure(self) -> None:
        self.assertEqual(classify_by_counts(passed=99, failed=1, skipped=0), "WARNING")
        self.assertEqual(classify_by_counts(passed=990, failed=10, skipped=0), "WARNING")

    def test_low_pass_rate_still_warning_not_failure(self) -> None:
        self.assertEqual(classify_by_counts(passed=85, failed=15, skipped=0), "WARNING")
        self.assertEqual(classify_by_counts(passed=19, failed=55, skipped=0), "WARNING")
        self.assertEqual(classify_by_counts(passed=2, failed=1, skipped=0), "WARNING")

    def test_classify_failure_when_zero_passed(self) -> None:
        self.assertEqual(classify_by_counts(passed=0, failed=5, skipped=0), "FAILURE")
        self.assertEqual(classify_by_counts(passed=0, failed=0, skipped=0), "FAILURE")


class ApplyTestFinalizeDisplayResultTest(unittest.TestCase):
    def test_partial_failures_are_warning_not_failure(self) -> None:
        payload = {
            "result": "WARNING",
            "successes": 21,
            "failures": 56,
            "skipped": 0,
            "note": "combined",
        }
        by_gate = {
            "bvt": json.dumps({"result": "SUCCESS", "successes": 5, "failures": 0, "skipped": 0}),
            "smoke": json.dumps(
                {"result": "WARNING", "successes": 19, "failures": 55, "skipped": 0}
            ),
        }
        out = apply_test_finalize_display_result(payload, by_gate=by_gate, test_gates="bvt,smoke")
        self.assertEqual(out["result"], "WARNING")

    def test_failures_never_promote_to_success(self) -> None:
        payload = {"result": "WARNING", "successes": 995, "failures": 5, "skipped": 0, "note": "smoke"}
        by_gate = {
            "smoke": json.dumps({"result": "WARNING", "successes": 995, "failures": 5, "skipped": 0}),
        }
        out = apply_test_finalize_display_result(payload, by_gate=by_gate, test_gates="smoke")
        self.assertEqual(out["result"], "WARNING")

    def test_zero_passed_is_failure(self) -> None:
        payload = {"result": "FAILURE", "successes": 0, "failures": 7, "skipped": 0, "note": "smoke"}
        by_gate = {
            "smoke": json.dumps({"result": "FAILURE", "successes": 0, "failures": 7, "skipped": 0}),
        }
        out = apply_test_finalize_display_result(payload, by_gate=by_gate, test_gates="smoke")
        self.assertEqual(out["result"], "FAILURE")


if __name__ == "__main__":
    raise SystemExit(unittest.main())
