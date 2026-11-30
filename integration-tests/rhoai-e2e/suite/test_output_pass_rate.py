"""TEST_OUTPUT severity for test-finalize / component aggregate.

Single severity model (no pass-rate tiers):

- SUCCESS (green): at least one test passed and nothing failed.
- WARNING (yellow, tasks only): at least one test passed but some failed.
- FAILURE (red): fatal only - no results, or zero tests passed.
"""

from __future__ import annotations


def gate_pass_rate(*, passed: int, failed: int, skipped: int = 0) -> float | None:
    """Share of executed tests passed: passed / (passed + failed).

    Information only (logging / notes); it no longer decides the result.
    """
    _ = skipped
    executed = passed + failed
    if executed <= 0:
        return None
    return passed / executed


def classify_by_counts(*, passed: int, failed: int, skipped: int = 0) -> str:
    """Map counts to Konflux TEST_OUTPUT result.

    Failed tests alone never make a task red: red is reserved for fatal outcomes
    (no test results at all, or zero passing tests).
    """
    _ = skipped
    if passed <= 0:
        return "FAILURE"
    if failed > 0:
        return "WARNING"
    return "SUCCESS"


# Backwards-compatible name used by report/finalize call sites.
classify_result_by_pass_rate = classify_by_counts


def _gate_test_counts(data: dict[str, object]) -> tuple[int, int, int]:
    passed = int(data.get("successes", data.get("passed", 0)) or 0)
    failed = int(data.get("failures", 0) or 0)
    skipped = int(data.get("skipped", 0) or 0)
    return passed, failed, skipped


def gate_test_output_with_pass_rate_result(data: dict[str, object]) -> dict[str, object]:
    """Return a copy of gate TEST_OUTPUT with ``result`` from the severity model."""
    passed, failed, skipped = _gate_test_counts(data)
    out = dict(data)
    out["result"] = classify_by_counts(passed=passed, failed=failed, skipped=skipped)
    return out
