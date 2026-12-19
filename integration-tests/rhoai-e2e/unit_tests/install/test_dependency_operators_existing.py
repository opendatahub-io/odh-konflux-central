#!/usr/bin/env python3
"""Tests for MaaS dependency probe messaging on PRODUCT=existing."""

from __future__ import annotations

import unittest
from unittest import mock

from install.dependency_operators import (  # noqa: E402
    _maas_deps_missing_message,
    custom_metrics_autoscaler_operator_ready,
    existing_smoke_without_install_dependencies,
    maas_dependency_operators_ready,
    patch_odh_gitops_keda_pod_selector,
    require_maas_dependency_operators,
)

class DependencyOperatorsExistingTest(unittest.TestCase):
    def test_existing_smoke_without_install_dependencies(self) -> None:
        with mock.patch.dict("os.environ", {"PRODUCT": ""}, clear=False):
            self.assertTrue(existing_smoke_without_install_dependencies())
        with mock.patch.dict(
            "os.environ",
            {"PRODUCT": "", "INSTALL_DEPENDENCIES": "true"},
            clear=False,
        ):
            self.assertFalse(existing_smoke_without_install_dependencies())
        with mock.patch.dict("os.environ", {"PRODUCT": "rhoai"}, clear=False):
            self.assertFalse(existing_smoke_without_install_dependencies())

    def test_message_mentions_install_dependencies_flag(self) -> None:
        with mock.patch.dict("os.environ", {"PRODUCT": ""}, clear=False):
            msg = _maas_deps_missing_message()
        self.assertIn("--install-dependencies", msg)

    def test_require_raises_with_retrigger_hint_on_existing(self) -> None:
        with (
            mock.patch.dict("os.environ", {"PRODUCT": ""}, clear=False),
            mock.patch(
                "install.dependency_operators.maas_dependency_operators_ready",
                return_value=False,
            ),
            mock.patch(
                "install.dependency_operators.authorino_deferred_to_component_prep",
                return_value=False,
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "--install-dependencies"):
                require_maas_dependency_operators()

    def test_patch_odh_gitops_keda_pod_selector(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            olm_root = Path(tmp)
            gitops = olm_root / "odh-gitops" / "scripts"
            gitops.mkdir(parents=True)
            script = gitops / "verify.sh"
            script.write_text('wait pods -l app=keda-operator\n', encoding="utf-8")
            patch_odh_gitops_keda_pod_selector(olm_root)
            self.assertIn(
                "name=custom-metrics-autoscaler-operator",
                script.read_text(encoding="utf-8"),
            )

    def test_maas_deps_ready_rhcl_15_uses_stack_functional_not_authorino_cr(self) -> None:
        with (
            mock.patch(
                "install.dependency_operators._rhcl_csv_for_maas_dependency_probe",
                return_value="rhcl-operator.v1.5.0",
            ),
            mock.patch("install.rhcl_deps.rhcl_stack_functional", return_value=True) as stack_fn,
        ):
            self.assertTrue(maas_dependency_operators_ready())
        stack_fn.assert_called_once_with(csv_name="rhcl-operator.v1.5.0")

    def test_custom_metrics_autoscaler_ready_checks_csv_and_pod(self) -> None:
        with mock.patch("install.dependency_operators.oc_run") as oc_run:
            oc_run.side_effect = [
                mock.Mock(returncode=0, stdout="custom-metrics-autoscaler.v2.19.0-1\tSucceeded\n"),
                mock.Mock(returncode=0, stdout="custom-metrics-autoscaler-operator-abc"),
            ]
            self.assertTrue(custom_metrics_autoscaler_operator_ready())



class ClusterOperatorPrereqEnsureTest(unittest.TestCase):
    def test_mariadb_already_succeeded_skips_apply(self) -> None:
        from install import dependency_operators as mod

        with mock.patch(
            "install.install_and_verify.pick_succeeded_csv_version", return_value="25.8.2"
        ), mock.patch.object(mod, "oc_run") as oc_run:
            mod.ensure_mariadb_operator()
        oc_run.assert_not_called()

    def test_mariadb_applies_pinned_subscription_when_missing(self) -> None:
        from install import dependency_operators as mod

        applied: list[str] = []

        def fake_oc_run(args, **kwargs):
            if args[:2] == ["get", "subscription"]:
                return mock.Mock(returncode=1, stdout="", stderr="")
            if args[:2] == ["apply", "-f"]:
                applied.append(kwargs.get("stdin_text") or "")
                return mock.Mock(returncode=0, stdout="", stderr="")
            raise AssertionError(f"unexpected oc_run args: {args}")

        with mock.patch(
            "install.install_and_verify.pick_succeeded_csv_version", return_value=None
        ), mock.patch.object(mod, "oc_run", side_effect=fake_oc_run), mock.patch.object(
            mod, "approve_pending_installplans", side_effect=[0, 0, 1]
        ), mock.patch.object(mod, "time") as fake_time:
            fake_time.monotonic = mock.Mock(side_effect=[0, 10, 20])
            fake_time.sleep = mock.Mock()
            with mock.patch(
                "install.install_and_verify.pick_succeeded_csv_version",
                side_effect=[None, None, "25.8.2"],
            ):
                mod.ensure_mariadb_operator()

        self.assertEqual(len(applied), 1)
        self.assertIn("startingCSV: mariadb-operator.v25.8.2", applied[0])
        self.assertIn("name: mariadb-operator", applied[0])
        self.assertIn("channel: alpha", applied[0])
        self.assertIn("community-operators", applied[0])

    def test_servicemesh_already_succeeded_subscription_present(self) -> None:
        from install import dependency_operators as mod

        with mock.patch.object(
            mod, "_subscription_exists", return_value=True
        ), mock.patch.object(
            mod, "approve_pending_installplans", return_value=0
        ), mock.patch(
            "install.install_and_verify.pick_succeeded_csv_version", return_value="3.4.0"
        ) as pick, mock.patch.object(mod, "_apply_subscription") as apply:
            mod.ensure_servicemesh_operator()
        apply.assert_not_called()
        pick.assert_called()

    def test_servicemesh_applies_manifest_when_missing(self) -> None:
        from install import dependency_operators as mod

        with mock.patch.object(
            mod, "_subscription_exists", return_value=False
        ), mock.patch.object(
            mod, "_apply_subscription"
        ) as apply, mock.patch.object(
            mod, "approve_pending_installplans", return_value=0
        ), mock.patch(
            "install.install_and_verify.pick_succeeded_csv_version", return_value="3.4.0"
        ), mock.patch.object(mod, "time") as fake_time:
            fake_time.monotonic = mock.Mock(side_effect=[0, 5])
            fake_time.sleep = mock.Mock()
            mod.ensure_servicemesh_operator()
        apply.assert_called_once_with(
            "servicemeshoperator3", "openshift-operators", "stable", "redhat-operators", ""
        )
