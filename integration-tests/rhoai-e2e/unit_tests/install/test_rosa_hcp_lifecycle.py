"""Tests for install.rosa_hcp_lifecycle (EC2-level ROSA HCP start/stop)."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from install import rosa_hcp_lifecycle

_AWS_ENV = {"AWS_ACCESS_KEY_ID": "AKIA", "AWS_SECRET_ACCESS_KEY": "secret"}
_S3_SOURCE = "rhoai-e2e-s3-konflux-rhoai1"


def _worker(instance_id: str, state: str) -> dict:
    return {
        "InstanceId": instance_id,
        "State": {"Name": state},
        "IamInstanceProfile": {"Arn": f"arn:aws:iam::109027702516:instance-profile/rosa-service-managed-production-abc-konflux-rhoai1-worker"},
    }


def _reservations(*instances: dict) -> dict:
    return {"Reservations": [{"Instances": list(instances)}]}


class ResolveClusterNameTests(unittest.TestCase):
    def test_s3_source_resolves_cluster_name(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.resolve_rosa_hcp_cluster_name(_S3_SOURCE), "konflux-rhoai1")

    def test_env_override_wins(self) -> None:
        with patch.dict(os.environ, {"ROSA_HCP_CLUSTER_NAME": "override-cluster"}):
            self.assertEqual(rosa_hcp_lifecycle.resolve_rosa_hcp_cluster_name(_S3_SOURCE), "override-cluster")

    def test_ephc_has_no_cluster_name(self) -> None:
        self.assertEqual(rosa_hcp_lifecycle.resolve_rosa_hcp_cluster_name("EPHC"), "")


class StartTests(unittest.TestCase):
    def _run_start(self, ec2: MagicMock, cluster_source: str = _S3_SOURCE, ocm_token: str = "") -> int:
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=ocm_token),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            return rosa_hcp_lifecycle.start(cluster_source)

    def test_ephc_is_noop(self) -> None:
        self.assertEqual(rosa_hcp_lifecycle.start("EPHC"), 0)

    def test_no_stopped_workers_is_noop(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.return_value = _reservations(_worker("i-1", "running"), _worker("i-2", "running"))
        self.assertEqual(self._run_start(ec2), 0)
        ec2.terminate_instances.assert_not_called()

    def test_no_workers_visible_fails_with_remediation_hint(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.return_value = _reservations()
        self.assertEqual(self._run_start(ec2), 1)
        ec2.terminate_instances.assert_not_called()

    def test_stopped_workers_are_terminated_and_replaced(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "stopped"), _worker("i-2", "stopped"), _worker("i-3", "stopped")),
            _reservations(_worker("i-4", "pending"), _worker("i-5", "pending"), _worker("i-6", "pending")),
            _reservations(_worker("i-4", "running"), _worker("i-5", "running"), _worker("i-6", "running")),
        ]
        self.assertEqual(self._run_start(ec2), 0)
        ec2.terminate_instances.assert_called_once_with(InstanceIds=["i-1", "i-2", "i-3"])

    def test_missing_aws_credentials_proceeds(self) -> None:
        with patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value={}):
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)

    def test_describe_failure_returns_1(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = RuntimeError("api error")
        self.assertEqual(self._run_start(ec2), 1)

    def test_only_non_worker_instances_fails_with_remediation_hint(self) -> None:
        ec2 = MagicMock()
        non_worker = _worker("i-9", "stopped")
        non_worker["IamInstanceProfile"] = {"Arn": "arn:aws:iam::109027702516:instance-profile/rosa-service-managed-production-abc-konflux-rhoai1-control-plane"}
        ec2.describe_instances.return_value = _reservations(non_worker)
        self.assertEqual(self._run_start(ec2), 1)
        ec2.terminate_instances.assert_not_called()


class StopTests(unittest.TestCase):
    def _run_stop(self, ec2: MagicMock, cluster_source: str = _S3_SOURCE) -> int:
        with (
            patch.dict(os.environ, {"NAMESPACE": "rhoai-tenant"}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.namespace_from_env", return_value="rhoai-tenant"),
            patch("install.rosa_hcp_lifecycle.wait_for_external_cluster_idle"),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            return rosa_hcp_lifecycle.stop(cluster_source)

    def test_running_workers_are_stopped(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "running"), _worker("i-2", "running")),
            _reservations(_worker("i-1", "stopping"), _worker("i-2", "stopping")),
            _reservations(_worker("i-1", "stopped"), _worker("i-2", "stopped")),
        ]
        self.assertEqual(self._run_stop(ec2), 0)
        ec2.stop_instances.assert_called_once_with(InstanceIds=["i-1", "i-2"])

    def test_no_running_workers_is_noop(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.return_value = _reservations(_worker("i-1", "stopped"))
        self.assertEqual(self._run_stop(ec2), 0)
        ec2.stop_instances.assert_not_called()

    def test_missing_aws_credentials_leaves_cluster_running(self) -> None:
        with patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value={}):
            self.assertEqual(rosa_hcp_lifecycle.stop(_S3_SOURCE), 0)


def _blocked_msg() -> str:
    return "Remediation is not allowed, the number of not started or unhealthy machines exceeds maxUnhealthy (total: 3, unhealthy: 3, maxUnhealthy: 2)"


def _ocm_dispatcher(calls: list, pool_seq: list):
    def fake_ocm(token, method, path, body=None):
        calls.append((method, path, body))
        if "search=" in path:
            return {"items": [{"id": "cid123"}]}
        if method == "GET" and path.endswith("/node_pools/workers"):
            current, message = pool_seq.pop(0) if pool_seq else (3, "")
            return {"replicas": 3, "status": {"current_replicas": current, "message": message}}
        if method == "PATCH" and path.endswith("/node_pools/workers"):
            return {"replicas": (body or {}).get("replicas")}
        raise AssertionError(f"unexpected OCM call {method} {path}")

    return fake_ocm


class OcmNudgeTests(unittest.TestCase):
    def _run_start(self, ec2: MagicMock, calls: list, pool_seq: list, token: str = "tok") -> int:
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=token),
            patch("install.rosa_hcp_lifecycle._ocm_request", side_effect=_ocm_dispatcher(calls, pool_seq)),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            return rosa_hcp_lifecycle.start(_S3_SOURCE)

    def test_zero_workers_nudges_pool_and_waits(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(),
            _reservations(_worker("i-4", "pending"), _worker("i-5", "pending"), _worker("i-6", "pending")),
            _reservations(_worker("i-4", "running"), _worker("i-5", "running"), _worker("i-6", "running")),
        ]
        calls: list = []
        pool_seq = [(0, _blocked_msg()), (2, "")]
        self.assertEqual(self._run_start(ec2, calls, pool_seq), 0)
        patches = [c for c in calls if c[0] == "PATCH"]
        self.assertEqual([c[2]["replicas"] for c in patches], [2, 3])
        ec2.terminate_instances.assert_not_called()

    def test_stopped_workers_nudges_blocked_pool_during_wait(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "stopped"), _worker("i-2", "stopped"), _worker("i-3", "stopped")),
            _reservations(),
            _reservations(_worker("i-4", "pending"), _worker("i-5", "pending"), _worker("i-6", "pending")),
            _reservations(_worker("i-4", "running"), _worker("i-5", "running"), _worker("i-6", "running")),
        ]
        calls: list = []
        pool_seq = [(0, _blocked_msg()), (2, "")]
        self.assertEqual(self._run_start(ec2, calls, pool_seq), 0)
        ec2.terminate_instances.assert_called_once_with(InstanceIds=["i-1", "i-2", "i-3"])
        patches = [c for c in calls if c[0] == "PATCH"]
        self.assertEqual([c[2]["replicas"] for c in patches], [2, 3])

    def test_zero_workers_without_ocm_token_returns_1(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.return_value = _reservations()
        self.assertEqual(self._run_start(ec2, [], [], token=""), 1)


class DiagnosticsMarkerTests(unittest.TestCase):
    def test_stop_aborts_when_diagnostics_marker_missing(self) -> None:
        import tempfile

        ec2 = MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.dict(os.environ, {"TESTS_PAYLOAD_DIR": tmp, "ROSA_HCP_STOP_WAIT_DIAGNOSTICS_SEC": "1"}, clear=False),
                patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
                patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
                patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
            ):
                os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
                self.assertEqual(rosa_hcp_lifecycle.stop(_S3_SOURCE), 1)
        ec2.stop_instances.assert_not_called()

    def test_stop_proceeds_when_marker_present(self) -> None:
        import tempfile

        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "running")),
            _reservations(_worker("i-1", "stopping")),
            _reservations(_worker("i-1", "stopped")),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".collect-diagnostics-done").write_text("done", encoding="utf-8")
            with (
                patch.dict(os.environ, {"TESTS_PAYLOAD_DIR": tmp, "NAMESPACE": "rhoai-tenant"}, clear=False),
                patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
                patch("install.rosa_hcp_lifecycle.namespace_from_env", return_value="rhoai-tenant"),
                patch("install.rosa_hcp_lifecycle.wait_for_external_cluster_idle"),
                patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
                patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
            ):
                os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
                self.assertEqual(rosa_hcp_lifecycle.stop(_S3_SOURCE), 0)
        ec2.stop_instances.assert_called_once_with(InstanceIds=["i-1"])

class LockMarkerTests(unittest.TestCase):
    def _run_stop(self, ec2: MagicMock, tests_shared: str | None, marker: bool) -> int:
        import tempfile

        if tests_shared is None:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("TESTS_SHARED", None)
                return self._stop(ec2)
        with tempfile.TemporaryDirectory() as tmp:
            if marker:
                Path(tmp, ".rhoai-e2e-cluster-acquired").write_text(_S3_SOURCE, encoding="utf-8")
            with patch.dict(os.environ, {"TESTS_SHARED": tmp}, clear=False):
                return self._stop(ec2)

    def _stop(self, ec2: MagicMock) -> int:
        with (
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle.namespace_from_env", return_value="rhoai-tenant"),
            patch("install.rosa_hcp_lifecycle.wait_for_external_cluster_idle"),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            return rosa_hcp_lifecycle.stop(_S3_SOURCE)

    def test_stop_refuses_without_acquisition_marker(self) -> None:
        ec2 = MagicMock()
        result = self._run_stop(ec2, "tmp", marker=False)
        self.assertEqual(result, 0)
        ec2.stop_instances.assert_not_called()
        ec2.describe_instances.assert_not_called()

    def test_stop_proceeds_with_acquisition_marker(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "running")),
            _reservations(_worker("i-1", "stopping")),
            _reservations(_worker("i-1", "stopped")),
        ]
        result = self._run_stop(ec2, "tmp", marker=True)
        self.assertEqual(result, 0)
        ec2.stop_instances.assert_called_once_with(InstanceIds=["i-1"])


class IdentityGateTests(unittest.TestCase):
    def test_tenant_secret_unconfirmed_is_noop(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.return_value = _reservations()
        ocm_calls: list = []

        def fake_ocm(token, method, path, body=None):
            ocm_calls.append((method, path, body))
            raise AssertionError("OCM must not be called for an unconfirmed cluster")

        with (
            patch.dict(os.environ, {"CLUSTER_SOURCE": "rhoai-e2e-kubeconfig-x", "ROSA_HCP_CLUSTER_NAME": "tenant-cluster"}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ocm_request", side_effect=fake_ocm),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            self.assertEqual(rosa_hcp_lifecycle.start("rhoai-e2e-kubeconfig-x"), 0)
        ec2.terminate_instances.assert_not_called()

    def test_tenant_secret_confirmed_hcp_nudges(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(),
            _reservations(_worker("i-4", "pending"), _worker("i-5", "pending"), _worker("i-6", "pending")),
            _reservations(_worker("i-4", "running"), _worker("i-5", "running"), _worker("i-6", "running")),
        ]
        calls: list = []
        pool_seq = [(0, _blocked_msg()), (2, "")]

        def fake_ocm(token, method, path, body=None):
            calls.append((method, path, body))
            if "search=" in path:
                return {"items": [{"id": "cid123"}]}
            if method == "GET" and path.endswith("/clusters/cid123"):
                return {"hypershift": {"enabled": True}}
            if method == "GET" and path.endswith("/node_pools/workers"):
                current, message = pool_seq.pop(0) if pool_seq else (3, "")
                return {"replicas": 3, "status": {"current_replicas": current, "message": message}}
            if method == "PATCH" and path.endswith("/node_pools/workers"):
                return {"replicas": (body or {}).get("replicas")}
            raise AssertionError(f"unexpected OCM call {method} {path}")

        with (
            patch.dict(os.environ, {"CLUSTER_SOURCE": "rhoai-e2e-kubeconfig-x", "ROSA_HCP_CLUSTER_NAME": "tenant-cluster"}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value="tok"),
            patch("install.rosa_hcp_lifecycle._ocm_request", side_effect=fake_ocm),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            self.assertEqual(rosa_hcp_lifecycle.start("rhoai-e2e-kubeconfig-x"), 0)
        patches = [c for c in calls if c[0] == "PATCH"]
        self.assertEqual([c[2]["replicas"] for c in patches], [2, 3])


class MarkerRoundtripTests(unittest.TestCase):
    def test_start_writes_name_marker_and_stop_resolves_it(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.dict(os.environ, {"TESTS_SHARED": tmp}, clear=False),
                patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
                patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
                patch("install.rosa_hcp_lifecycle._ec2_client") as ec2_factory,
                patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
            ):
                ec2 = ec2_factory.return_value
                ec2.describe_instances.return_value = _reservations(_worker("i-1", "running"), _worker("i-2", "running"))
                os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
                self.assertEqual(rosa_hcp_lifecycle.start("rhoai-e2e-s3-konflux-rhoai1"), 0)
                self.assertEqual(
                    Path(tmp, ".rhoai-e2e-rosa-hcp-cluster-name").read_text(encoding="utf-8").strip(),
                    "konflux-rhoai1",
                )
                self.assertEqual(
                    rosa_hcp_lifecycle.resolve_rosa_hcp_cluster_name("rhoai-e2e-kubeconfig-x", None),
                    "konflux-rhoai1",
                )



class ReplacementWorkerStoppedTests(unittest.TestCase):
    def test_replacement_worker_stopping_mid_wait_does_not_raise_target(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "running"), _worker("i-2", "stopped")),
            _reservations(_worker("i-1", "running"), _worker("i-9", "pending")),
            _reservations(_worker("i-1", "running"), _worker("i-9", "stopped")),
            _reservations(_worker("i-1", "running"), _worker("i-10", "pending")),
            _reservations(_worker("i-1", "running"), _worker("i-10", "running")),
        ]
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)
        self.assertEqual(
            [c.kwargs.get("InstanceIds") for c in ec2.terminate_instances.call_args_list],
            [["i-2"], ["i-9"]],
        )

    def test_entry_stopped_plus_stopping_workers_count_toward_target(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-2", "stopped"), _worker("i-3", "stopping")),
            _reservations(_worker("i-9", "pending"), _worker("i-3", "stopped")),
            _reservations(_worker("i-9", "running"), _worker("i-10", "pending")),
            _reservations(_worker("i-9", "running"), _worker("i-10", "running")),
        ]
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)
        self.assertEqual(
            [c.kwargs.get("InstanceIds") for c in ec2.terminate_instances.call_args_list],
            [["i-2"], ["i-3"]],
        )

class RunningWorkerFlipsStoppedTests(unittest.TestCase):
    def test_running_worker_flipping_stopped_does_not_raise_target(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "running"), _worker("i-2", "stopped")),
            _reservations(_worker("i-1", "stopped")),
            _reservations(_worker("i-3", "pending"), _worker("i-4", "pending")),
            _reservations(_worker("i-3", "running"), _worker("i-4", "running")),
        ]
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)
        self.assertEqual(
            [c.kwargs.get("InstanceIds") for c in ec2.terminate_instances.call_args_list],
            [["i-2"], ["i-1"]],
        )


class ResolverOrderTests(unittest.TestCase):
    def test_refreshed_kubeconfig_preferred_over_marker(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".rhoai-e2e-rosa-hcp-cluster-name").write_text("marker-cluster", encoding="utf-8")
            bootstrap = Path(tmp, "kubeconfig")
            bootstrap.write_text("placeholder", encoding="utf-8")
            with (
                patch.dict(os.environ, {"TESTS_SHARED": tmp}, clear=False),
                patch("install.rosa_hcp_lifecycle.cluster_label_from_kubeconfig", return_value="kube-cluster"),
            ):
                os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
                self.assertEqual(
                    rosa_hcp_lifecycle.resolve_rosa_hcp_cluster_name("rhoai-e2e-kubeconfig-x", bootstrap),
                    "kube-cluster",
                )

class NudgeRestoreTests(unittest.TestCase):
    def test_restore_desired_after_poll_failure(self) -> None:
        calls: list = []

        def fake_ocm(token, method, path, body=None):
            calls.append((method, path, body))
            if "search=" in path:
                return {"items": [{"id": "cid123"}]}
            if method == "GET" and path.endswith("/node_pools/workers"):
                if len([c for c in calls if c[0] == "GET" and c[1].endswith("/node_pools/workers")]) == 1:
                    return {"replicas": 3, "status": {"current_replicas": 0, "message": _blocked_msg()}}
                raise TimeoutError("poll exploded")
            if method == "PATCH" and path.endswith("/node_pools/workers"):
                return {"replicas": (body or {}).get("replicas")}
            raise AssertionError(f"unexpected OCM call {method} {path}")

        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value="tok"),
            patch("install.rosa_hcp_lifecycle._ocm_request", side_effect=fake_ocm),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            ok, desired = rosa_hcp_lifecycle._ocm_nudge("konflux-rhoai1")
        patches = [c for c in calls if c[0] == "PATCH"]
        self.assertEqual([c[2]["replicas"] for c in patches], [2, 3])
        self.assertTrue(ok)  # restore succeeded; the wait loop is the real gate
        self.assertEqual(desired, 3)

    def test_restore_failure_reports_not_ok(self) -> None:
        calls: list = []

        def fake_ocm(token, method, path, body=None):
            calls.append((method, path, body))
            if "search=" in path:
                return {"items": [{"id": "cid123"}]}
            if method == "GET" and path.endswith("/node_pools/workers"):
                return {"replicas": 3, "status": {"current_replicas": 0, "message": _blocked_msg()}}
            if method == "PATCH" and path.endswith("/node_pools/workers"):
                if (body or {}).get("replicas") == 3:
                    raise TimeoutError("restore exploded")
                return {"replicas": 2}
            raise AssertionError(f"unexpected OCM call {method} {path}")

        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value="tok"),
            patch("install.rosa_hcp_lifecycle._ocm_request", side_effect=fake_ocm),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            ok, desired = rosa_hcp_lifecycle._ocm_nudge("konflux-rhoai1")
        patches = [c for c in calls if c[0] == "PATCH"]
        self.assertEqual([c[2]["replicas"] for c in patches], [2, 3])
        self.assertFalse(ok)
        self.assertEqual(desired, 3)

    def test_scale_down_failure_restores_desired(self) -> None:
        calls: list = []

        def fake_ocm(token, method, path, body=None):
            calls.append((method, path, body))
            if "search=" in path:
                return {"items": [{"id": "cid123"}]}
            if method == "GET" and path.endswith("/node_pools/workers"):
                return {"replicas": 3, "status": {"current_replicas": 0, "message": _blocked_msg()}}
            if method == "PATCH" and path.endswith("/node_pools/workers"):
                raise TimeoutError("patch exploded")
            raise AssertionError(f"unexpected OCM call {method} {path}")

        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value="tok"),
            patch("install.rosa_hcp_lifecycle._ocm_request", side_effect=fake_ocm),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            ok, desired = rosa_hcp_lifecycle._ocm_nudge("konflux-rhoai1")
        patches = [c for c in calls if c[0] == "PATCH"]
        self.assertEqual([c[2]["replicas"] for c in patches], [2, 3])
        self.assertFalse(ok)
        self.assertEqual(desired, 3)


class BusyRefusalTests(unittest.TestCase):
    def test_stop_refuses_when_cluster_busy(self) -> None:
        import tempfile

        ec2 = MagicMock()
        ec2.describe_instances.return_value = _reservations(_worker("i-1", "running"))
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".rhoai-e2e-cluster-acquired").write_text(_S3_SOURCE, encoding="utf-8")
            with (
                patch.dict(os.environ, {"TESTS_SHARED": tmp, "NAMESPACE": "rhoai-tenant"}, clear=False),
                patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
                patch("install.rosa_hcp_lifecycle.namespace_from_env", return_value="rhoai-tenant"),
                patch("install.rosa_hcp_lifecycle.pipeline_run_name_from_env", return_value="pr-self"),
                patch(
                    "install.rosa_hcp_lifecycle.wait_for_external_cluster_idle",
                    side_effect=rosa_hcp_lifecycle.AppError("cluster busy: active=[pr-other]", 1),
                ),
                patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
                patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
            ):
                os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
                self.assertEqual(rosa_hcp_lifecycle.stop(_S3_SOURCE), 0)
        ec2.stop_instances.assert_not_called()

class DoubleCountRegressionTests(unittest.TestCase):
    def test_transitional_worker_flipping_stopped_does_not_bump_target(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "pending")),
            _reservations(_worker("i-1", "stopped")),
            _reservations(_worker("i-2", "pending")),
            _reservations(_worker("i-2", "running")),
        ]
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)
        # transitional i-1 is terminated once when it flips stopped; no extra terminate
        self.assertEqual(
            [c.kwargs.get("InstanceIds") for c in ec2.terminate_instances.call_args_list],
            [["i-1"]],
        )

    def test_failed_midwait_terminate_is_retried_on_next_poll(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "stopped")),
            _reservations(_worker("i-9", "stopped")),
            _reservations(_worker("i-9", "stopped")),
            _reservations(_worker("i-8", "running"), _worker("i-9", "running")),
        ]
        ec2.terminate_instances.side_effect = [None, RuntimeError("api blip"), None]
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)
        self.assertEqual(
            [c.kwargs.get("InstanceIds") for c in ec2.terminate_instances.call_args_list],
            [["i-1"], ["i-9"], ["i-9"]],
        )
class PaginationTests(unittest.TestCase):
    def test_describe_instances_paginates(self) -> None:
        ec2 = MagicMock()
        worker_stopped = _worker("i-1", "stopped")
        ec2.describe_instances.side_effect = [
            {"Reservations": [{"Instances": []}], "NextToken": "page2"},
            _reservations(worker_stopped),
            _reservations(_worker("i-2", "pending")),
            _reservations(_worker("i-2", "running")),
        ]
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)
        self.assertEqual(ec2.describe_instances.call_count >= 2, True)
        # terminate called for i-1 after paginated discovery
        ec2.terminate_instances.assert_called_once_with(InstanceIds=["i-1"])


class PendingTransitionTests(unittest.TestCase):
    def test_start_waits_when_workers_pending_no_stopped(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "pending"), _worker("i-2", "pending")),
            _reservations(_worker("i-1", "pending"), _worker("i-2", "pending")),
            _reservations(_worker("i-1", "running"), _worker("i-2", "running")),
        ]
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)

    def test_wait_terminates_workers_that_turn_stopped_mid_wait(self) -> None:
        ec2 = MagicMock()
        ec2.describe_instances.side_effect = [
            _reservations(_worker("i-1", "stopped")),
            _reservations(_worker("i-9", "stopped")),
            _reservations(_worker("i-8", "running"), _worker("i-9", "pending")),
            _reservations(_worker("i-8", "running"), _worker("i-9", "running")),
        ]
        with (
            patch.dict(os.environ, {}, clear=False),
            patch("install.rosa_hcp_lifecycle.load_hcp_install_aws_credentials", return_value=dict(_AWS_ENV)),
            patch("install.rosa_hcp_lifecycle.load_ocm_access_token", return_value=""),
            patch("install.rosa_hcp_lifecycle._ec2_client", return_value=ec2),
            patch("install.rosa_hcp_lifecycle.time.sleep", return_value=None),
        ):
            os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
            self.assertEqual(rosa_hcp_lifecycle.start(_S3_SOURCE), 0)
        self.assertEqual(
            [c.kwargs.get("InstanceIds") for c in ec2.terminate_instances.call_args_list],
            [["i-1"], ["i-9"]],
        )


class BootstrapNameResolutionTests(unittest.TestCase):
    def test_secret_source_uses_kubeconfig_label(self) -> None:
        import tempfile

        with tempfile.NamedTemporaryFile() as tmp:
            with (
                patch("install.rosa_hcp_lifecycle.cluster_label_from_kubeconfig", return_value="my-cluster") as label,
                patch.dict(os.environ, {}, clear=False),
            ):
                os.environ.pop("ROSA_HCP_CLUSTER_NAME", None)
                name = rosa_hcp_lifecycle.resolve_rosa_hcp_cluster_name(
                    "rhoai-e2e-kubeconfig-my-cluster",
                    Path(tmp.name),
                )
        self.assertEqual(name, "my-cluster")
        label.assert_called_once()


if __name__ == "__main__":
    unittest.main()
