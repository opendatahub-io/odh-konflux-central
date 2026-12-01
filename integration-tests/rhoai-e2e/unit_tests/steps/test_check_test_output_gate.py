"""Tests for shared TEST_OUTPUT gate checks."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from steps.check_test_output_gate import check_test_output_file, check_test_output_json

class CheckTestOutputGateTest(unittest.TestCase):
    def test_warning_allows_partial_pass(self) -> None:
        ec, msg = check_test_output_json(
            {
                "result": "WARNING",
                "successes": 1,
                "failures": 0,
                "skipped": 1,
                "note": "bvt: 50% pass rate (1 passed, 0 failed, 1 skipped)",
            },
            gate_label="BVT",
            allow_all_skipped_note_prefix="bvt:",
        )
        self.assertEqual(ec, 0)
        self.assertIn("50%", msg)

    def test_strict_flag_no_longer_fails_partial_pass(self) -> None:
        """Some failed tests stay yellow; the strict flag is a no-op now."""
        ec, msg = check_test_output_json(
            {
                "result": "WARNING",
                "successes": 4,
                "failures": 1,
                "note": "bvt: 4 passed, 1 failed",
            },
            gate_label="BVT",
            strict=True,
        )
        self.assertEqual(ec, 0)
        self.assertIn("4 passed", msg)

    def test_failure_with_zero_passed_fails(self) -> None:
        ec, msg = check_test_output_json(
            {"result": "FAILURE", "successes": 0, "failures": 7, "note": "bvt: precheck failed"},
            gate_label="BVT",
        )
        self.assertEqual(ec, 1)
        self.assertIn("FAILURE", msg)

    def test_non_strict_warning_with_failures_passes(self) -> None:
        ec, msg = check_test_output_json(
            {
                "result": "WARNING",
                "successes": 33,
                "failures": 2,
                "note": "smoke: 22% pass rate",
            },
            gate_label="Smoke",
            strict=False,
        )
        self.assertEqual(ec, 0)

