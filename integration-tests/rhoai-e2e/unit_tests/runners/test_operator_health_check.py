"""Unit tests for the operator-health fail-fast in component cluster prep."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from runners import orchestrator


def _doc(items):
    return json.dumps({"items": items})


def _deploy(name, replicas=1, ready=1):
    return {
        "metadata": {"name": name},
        "spec": {"replicas": replicas},
        "status": {"readyReplicas": ready},
    }


class WedgedOperatorDeploymentsTest(unittest.TestCase):
    @patch("runners.orchestrator.oc_run")
    def test_no_deployments_wedged(self, oc_run) -> None:
        oc_run.return_value = type(
            "R", (), {"returncode": 0, "stdout": _doc([_deploy("ds-pipeline-operator", 1, 1)]), "stderr": ""}
        )()
        self.assertEqual(orchestrator._wedged_operator_deployments(), [])

    @patch("runners.orchestrator.oc_run")
    def test_detects_zero_ready_operator(self, oc_run) -> None:
        oc_run.return_value = type(
            "R",
            (),
            {
                "returncode": 0,
                "stdout": _doc([
                    _deploy("ds-pipeline-operator", 1, 0),
                    _deploy("rhods-operator", 1, 1),
                ]),
                "stderr": "",
            },
        )()
        self.assertEqual(
            orchestrator._wedged_operator_deployments(),
            ["redhat-ods-applications/ds-pipeline-operator (0/1 ready)"],
        )

    @patch("runners.orchestrator.oc_run")
    def test_ignores_desired_zero_deployments(self, oc_run) -> None:
        oc_run.return_value = type(
            "R",
            (),
            {
                "returncode": 0,
                "stdout": _doc([_deploy("removed-operator", 0, 0)]),
                "stderr": "",
            },
        )()
        self.assertEqual(orchestrator._wedged_operator_deployments(), [])

    @patch("runners.orchestrator.oc_run")
    def test_oc_failure_is_not_fatal(self, oc_run) -> None:
        oc_run.return_value = type("R", (), {"returncode": 1, "stdout": "", "stderr": "Forbidden"})()
        self.assertEqual(orchestrator._wedged_operator_deployments(), [])

    @patch("runners.orchestrator._wedged_operator_deployments", return_value=["redhat-ods-applications/ds-pipeline-operator (0/1 ready)"])
    def test_prepare_aborts_fast_on_wedged(self, _wedged) -> None:
        with self.assertRaises(SystemExit):
            orchestrator.prepare_cluster_for_components()

    @patch.dict("os.environ", {"COMPONENTS_CSV": "workbenches"})
    @patch("runners.orchestrator.mark_cluster_prep_done")
    @patch("runners.orchestrator.prepare_components_for_smoke", return_value=True)
    @patch("runners.orchestrator.stage_git_for_prereqs")
    @patch("runners.orchestrator.stage_pyyaml_for_pytest")
    @patch("runners.orchestrator.stage_oc_for_pytest")
    @patch("runners.orchestrator.wait_gateway_config_ready", return_value=True)
    @patch("runners.orchestrator.load_shift_left_env_from_mount")
    @patch("runners.orchestrator.ensure_runtime_vault_env")
    @patch("runners.orchestrator._wedged_operator_deployments", return_value=[])
    def test_prepare_proceeds_when_clean(
        self, _wedged, _vault, _shift, _gateway, _oc, _yaml, _git, _prepare, _mark
    ) -> None:
        orchestrator.prepare_cluster_for_components()
        _prepare.assert_called_once()

    @patch.dict("os.environ", {"COLLECT_ONLY": "1", "COMPONENT_TEST_COLLECT_ONLY": "1"})
    @patch("runners.orchestrator._wedged_operator_deployments")
    def test_collect_only_skips_health_check(self, wedged) -> None:
        orchestrator.prepare_cluster_for_components(collect_only=True)
        wedged.assert_not_called()


if __name__ == "__main__":
    unittest.main()
