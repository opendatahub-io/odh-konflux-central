#!/usr/bin/env python3
"""Unit tests for rhoai-e2e-dsc-install.yaml resolution."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from install.dsc_install import _build_dsc_smoke_yaml
from install.dsc_install_policy import (
    default_dsc_install_policy_path,
    load_dsc_install_policy,
    resolve_managed_dsc_keys,
    stale_removed_dsc_keys_for_smoke,
)

class DscInstallPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.policy_path = default_dsc_install_policy_path()
        cls.doc = load_dsc_install_policy(cls.policy_path)
        cls._chart_validate = patch(
            "install.dsc_install_policy._maybe_validate_managed_keys_against_chart"
        )
        cls._chart_install_removed = patch(
            "install.dsc_install_policy._chart_policy_install_removed",
            return_value=frozenset(),
        )
        cls._chart_validate.start()
        cls._chart_install_removed.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._chart_validate.stop()
        cls._chart_install_removed.stop()

    def test_policy_loads_smoke_mappings(self) -> None:
        self.assertIn("ogx", self.doc.smoke_components)
        self.assertEqual(self.doc.smoke_components["ogx"].keys, ("ogx",))

    def test_35_install_defers_ogx_spark(self) -> None:
        csv = "ogx,spark_operator,trainer,workbenches"
        managed = resolve_managed_dsc_keys(
            csv,
            "3.5.0-ea.2",
            for_install=True,
        )
        self.assertIn("trainer", managed)
        self.assertIn("workbenches", managed)
        self.assertNotIn("ogx", managed)
        self.assertNotIn("sparkoperator", managed)

    def test_install_path_skips_components_smoke_catalog(self) -> None:
        with patch(
            "suite.component_catalog.load_components_smoke_catalog",
            side_effect=AssertionError("catalog must not load during install DSC resolve"),
        ):
            managed = resolve_managed_dsc_keys(
                "ogx",
                "3.5.0-ea.2",
                for_install=True,
            )
        self.assertEqual(managed, set())

    def test_36_install_defers_codeflare_for_codeflare_sdk(self) -> None:
        managed = resolve_managed_dsc_keys(
            "codeflare_sdk",
            "3.6.0-ea.2",
            for_install=True,
        )
        self.assertIn("ray", managed)
        self.assertNotIn("codeflare", managed)

    def test_runtime_prep_enables_ogx(self) -> None:
        managed = resolve_managed_dsc_keys("ogx", for_install=False)
        self.assertEqual(managed, {"ogx"})

    def test_pre35_trainer_maps_to_trainer_only(self) -> None:
        managed = resolve_managed_dsc_keys("trainer", "3.4.0", for_install=True)
        self.assertEqual(managed, {"trainer"})

    def test_build_yaml_matches_jenkins_35_install(self) -> None:
        csv = "ogx,spark_operator,trainer,workbenches"
        yaml_doc = _build_dsc_smoke_yaml(
            csv,
            defer_for_install=True,
            operator_version="3.5.0-ea.2",
            enable_models_as_service=False,
        )
        self.assertIn("    ogx:\n      managementState: Removed", yaml_doc)
        self.assertNotIn("llamastackoperator:", yaml_doc)
        self.assertIn("    sparkoperator:\n      managementState: Removed", yaml_doc)
        self.assertIn("    trainer:\n      managementState: Managed", yaml_doc)
        self.assertNotIn("trainingoperator:", yaml_doc)

    def test_stale_removed_for_workbenches_on_35(self) -> None:
        stale = stale_removed_dsc_keys_for_smoke("workbenches", "3.5.0-ea.2")
        self.assertIn("ogx", stale)
        self.assertIn("sparkoperator", stale)
        self.assertIn("codeflare", stale)
        self.assertNotIn("trustyai", stale)

    def test_stale_removed_when_ogx_managed_on_35(self) -> None:
        stale = stale_removed_dsc_keys_for_smoke("ogx", "3.5.0-ea.2")
        self.assertNotIn("ogx", stale)
        self.assertIn("sparkoperator", stale)

    def test_full_matrix_on_35_keeps_ogx_dsc_keys(self) -> None:
        csv = (
            "workbenches,model_registry,model_server,model_runtime,maas_billing,"
            "ai_pipelines,kuberay,mlflow,ogx,ai_safety_lmeval,dashboard_cypress"
        )
        managed = resolve_managed_dsc_keys(csv, "3.5.0-ea.2", for_install=False)
        self.assertIn("ogx", managed)
        self.assertNotIn("trainingoperator", managed)

    def test_ogx_selection_without_operator_version(self) -> None:
        managed = resolve_managed_dsc_keys("ogx", "", for_install=False)
        self.assertIn("ogx", managed)

    def test_ai_safety_evalhub_enables_trustyai(self) -> None:
        managed = resolve_managed_dsc_keys("ai_safety_evalhub", "3.6.0-ea.1", for_install=False)
        self.assertEqual(managed, {"trustyai", "kserve"})

    def test_trainer_36_maps_to_trainer_only(self) -> None:
        with patch(
            "install.dsc_install_policy._version_gated_smoke_ids",
            return_value=frozenset(),
        ):
            managed = resolve_managed_dsc_keys(
                "trainer",
                "3.6.0-ea.1",
                for_install=False,
            )
        self.assertEqual(managed, {"trainer"})


class BatchEnsureDscManagedTest(unittest.TestCase):
    @patch("install.dsc_install._resolve_operator_version_for_dsc", return_value="")
    @patch("install.dsc_install._cr_exists", return_value=True)
    @patch("install.dsc_install.dsc_component_management_state", return_value="Managed")
    @patch("install.dsc_install.ensure_dsc_component_removed")
    @patch("install.dsc_install.ensure_dsc_component_managed")
    def test_does_not_reenable_llamastack_when_ogx_selected(
        self,
        ensure_managed,
        ensure_removed,
        _state,
        _exists,
        _ver,
    ) -> None:
        from install.dsc_install import batch_ensure_dsc_managed_for_smoke

        batch_ensure_dsc_managed_for_smoke({"ogx"})
        ensure_removed.assert_called_with("llamastackoperator")
        managed_keys = [call.args[0] for call in ensure_managed.call_args_list]
        self.assertIn("ogx", managed_keys)
        self.assertNotIn("llamastackoperator", managed_keys)


class ReconcileStaleDscAigatewayTest(unittest.TestCase):
    @patch(
        "install.dsc_install_policy.stale_removed_dsc_keys_for_smoke",
        return_value=frozenset({"aigateway", "ogx"}),
    )
    @patch("install.dsc_install.uses_aigateway_models_as_a_service", return_value=True)
    @patch("install.dsc_install._resolve_operator_version_for_dsc", return_value="3.6.0-ea.2")
    @patch("install.dsc_install._cr_exists", return_value=True)
    @patch("install.dsc_install.dsc_component_management_state", return_value="Managed")
    @patch("install.dsc_install.ensure_dsc_component_removed")
    def test_keeps_aigateway_when_maas_selected(
        self, ensure_removed, _state, _exists, _ver, _use, _stale
    ) -> None:
        from install.dsc_install import reconcile_stale_dsc_components_for_smoke

        reconcile_stale_dsc_components_for_smoke({"maas_billing"})
        removed = [call.args[0] for call in ensure_removed.call_args_list]
        self.assertNotIn("aigateway", removed)
        self.assertIn("ogx", removed)

    @patch(
        "install.dsc_install_policy.stale_removed_dsc_keys_for_smoke",
        return_value=frozenset({"aigateway", "ogx"}),
    )
    @patch("install.dsc_install.uses_aigateway_models_as_a_service", return_value=True)
    @patch("install.dsc_install._resolve_operator_version_for_dsc", return_value="3.6.0-ea.2")
    @patch("install.dsc_install._cr_exists", return_value=True)
    @patch("install.dsc_install.dsc_component_management_state", return_value="Managed")
    @patch("install.dsc_install.ensure_dsc_component_removed")
    def test_removes_aigateway_when_maas_not_selected(
        self, ensure_removed, _state, _exists, _ver, _use, _stale
    ) -> None:
        from install.dsc_install import reconcile_stale_dsc_components_for_smoke

        reconcile_stale_dsc_components_for_smoke({"workbenches"})
        removed = [call.args[0] for call in ensure_removed.call_args_list]
        self.assertIn("aigateway", removed)


class EnsureDscComponentRemovedAigatewayTest(unittest.TestCase):
    @patch("install.dsc_install._dsc_crd_supports_aigateway_models_as_a_service", return_value=True)
    @patch("install.dsc_install._cr_exists", return_value=True)
    @patch("install.dsc_install.oc_run")
    def test_aigateway_removal_also_clears_submodule(
        self, oc_run, _exists, _supports
    ) -> None:
        import json

        from install.dsc_install import ensure_dsc_component_removed

        oc_run.return_value = type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        ensure_dsc_component_removed("aigateway")
        patch_doc = oc_run.call_args.args[0][-1]
        components = json.loads(patch_doc)["spec"]["components"]
        self.assertEqual(components["aigateway"]["managementState"], "Removed")
        self.assertEqual(
            components["aigateway"]["modelsAsAService"]["managementState"], "Removed"
        )

    @patch("install.dsc_install._dsc_crd_supports_aigateway_models_as_a_service", return_value=True)
    @patch("install.dsc_install._cr_exists", return_value=True)
    @patch("install.dsc_install.oc_run")
    def test_other_components_stay_parent_only(self, oc_run, _exists, _supports) -> None:
        import json

        from install.dsc_install import ensure_dsc_component_removed

        oc_run.return_value = type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        ensure_dsc_component_removed("llamastackoperator")
        patch_doc = oc_run.call_args.args[0][-1]
        components = json.loads(patch_doc)["spec"]["components"]
        self.assertEqual(
            components["llamastackoperator"], {"managementState": "Removed"}
        )


if __name__ == "__main__":
    raise SystemExit(unittest.main())
