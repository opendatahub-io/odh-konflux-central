"""Unit tests for OLM PackageManifest wait helpers."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from install import install_and_verify as iav

_PM_JSON = {
    "status": {
        "catalogSource": "rhoai-catalog-dev",
        "channels": [
            {"name": "beta", "currentCSV": "rhods-operator.3.5.0-ea.2"},
            {"name": "stable", "currentCSV": "rhods-operator.2.25.7"},
        ],
    }
}

class PackagemanifestWaitTest(unittest.TestCase):
    def test_packagemanifest_channel_csv_matches_catalog_and_channel(self) -> None:
        proc = patch.object(
            iav,
            "_packagemanifest_doc_for_catalog",
            return_value=_PM_JSON,
        )
        with proc:
            csv = iav.packagemanifest_channel_csv("rhods-operator", "rhoai-catalog-dev", "beta")
        self.assertEqual(csv, "rhods-operator.3.5.0-ea.2")

    def test_packagemanifest_channel_csv_wrong_catalog(self) -> None:
        proc = patch.object(
            iav,
            "_packagemanifest_doc_for_catalog",
            return_value=None,
        )
        with proc:
            csv = iav.packagemanifest_channel_csv("rhods-operator", "other-catalog", "beta")
        self.assertIsNone(csv)

    def test_packagemanifest_doc_for_catalog_prefers_label_selector(self) -> None:
        listed = {
            "items": [
                {
                    "metadata": {"name": "rhods-operator"},
                    "status": {"catalogSource": "rhoai-catalog-dev", "channels": []},
                }
            ]
        }
        with patch.object(
            iav,
            "oc_run",
            return_value=type("R", (), {"returncode": 0, "stdout": json.dumps(listed)})(),
        ):
            doc = iav._packagemanifest_doc_for_catalog("rhods-operator", "rhoai-catalog-dev")
        self.assertEqual((doc or {}).get("status", {}).get("catalogSource"), "rhoai-catalog-dev")

    def test_wait_packagemanifest_ready_succeeds_when_csv_appears(self) -> None:
        with (
            patch.object(iav, "packagemanifest_channel_csv", side_effect=[None, "rhods-operator.3.5.0-ea.2"]),
            patch.object(iav.time, "time", side_effect=[100, 100, 101, 101]),
            patch.object(iav.time, "sleep"),
        ):
            csv = iav.wait_packagemanifest_ready("rhods-operator", "rhoai-catalog-dev", "beta", 200)
        self.assertEqual(csv, "rhods-operator.3.5.0-ea.2")

    def test_patch_oc_wait_sh_updates_default_namespace(self) -> None:
        for namespace_line in ('local namespace="${2:-default}"', 'local namespace="${2}"'):
            with self.subTest(namespace_line=namespace_line), tempfile.TemporaryDirectory() as tmp:
                utils = Path(tmp) / "utils"
                utils.mkdir()
                oc_wait = utils / "oc_wait.sh"
                oc_wait.write_text(f"oc_wait_for_csv() {{\n    {namespace_line}\n}}\n", encoding="utf-8")

                iav.patch_oc_wait_sh(Path(tmp), "redhat-ods-operator")

                self.assertIn('local namespace="${2:-redhat-ods-operator}"', oc_wait.read_text(encoding="utf-8"))

    def test_patch_oc_wait_csv_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            utils = Path(tmp) / "utils"
            utils.mkdir()
            oc_wait = utils / "oc_wait.sh"
            oc_wait.write_text(
                "oc_wait_for_ip() {\n  for i in {1..10}; do\n    echo wait\n  done\n}\n"
                "oc_wait_for_csv() {\n  for i in {1..60}; do\n    echo csv\n  done\n}\n",
                encoding="utf-8",
            )
            iav.patch_oc_wait_csv_timeout(Path(tmp), retries=120)
            text = oc_wait.read_text(encoding="utf-8")
            self.assertIn("for i in {1..120};", text)
            self.assertIn("for i in {1..10};", text)

    def test_patch_oc_wait_install_plan_timeout(self) -> None:
        for ip_loop in ("{1..10};", "{1..60};"):
            with self.subTest(ip_loop=ip_loop), tempfile.TemporaryDirectory() as tmp:
                utils = Path(tmp) / "utils"
                utils.mkdir()
                oc_wait = utils / "oc_wait.sh"
                oc_wait.write_text(
                    f"oc_wait_for_ip() {{\n  for i in {ip_loop} do\n    echo wait\n  done\n"
                    "oc_wait_for_csv() {\n  for i in {1..10}; do\n    echo csv\n  done\n",
                    encoding="utf-8",
                )
                iav.patch_oc_wait_install_plan_timeout(Path(tmp), retries=90)
                text = oc_wait.read_text(encoding="utf-8")
                self.assertIn("for i in {1..90};", text)
                self.assertIn("oc_wait_for_csv() {\n  for i in {1..10};", text)

    def test_patch_manifest_install_plan_automatic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "install-rhods-operator.yaml"
            manifest.write_text(
                "spec:\n  installPlanApproval: Manual\n  channel: beta\n",
                encoding="utf-8",
            )
            iav.patch_manifest_install_plan_automatic(manifest)
            self.assertIn("installPlanApproval: Automatic", manifest.read_text(encoding="utf-8"))

    def test_patch_manifest_channel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "install-rhods-operator.yaml"
            manifest.write_text(
                "spec:\n  channel: fast\n  name: rhods-operator\n",
                encoding="utf-8",
            )
            iav.patch_manifest_channel(manifest, "beta")
            self.assertIn("channel: beta", manifest.read_text(encoding="utf-8"))
            self.assertNotIn("channel: fast", manifest.read_text(encoding="utf-8"))

    def test_patch_manifest_starting_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "install-rhods-operator.yaml"
            manifest.write_text(
                'spec:\n  channel: beta\n  startingCSV: ""\n',
                encoding="utf-8",
            )
            iav.patch_manifest_starting_csv(manifest, "rhods-operator.3.5.0-ea.2")
            self.assertIn('startingCSV: "rhods-operator.3.5.0-ea.2"', manifest.read_text(encoding="utf-8"))

    def test_subscription_bundle_unpack_in_progress(self) -> None:
        sub = {"status": {"conditions": [{"type": "BundleUnpacking", "status": "True"}]}}
        with patch.object(
            iav,
            "oc_run",
            return_value=type("R", (), {"returncode": 0, "stdout": json.dumps(sub)})(),
        ):
            self.assertTrue(iav.subscription_bundle_unpack_in_progress("rhods-operator", "redhat-ods-operator"))

    def test_wait_subscription_bundle_unpacked_when_not_unpacking(self) -> None:
        sub = {
            "status": {
                "currentCSV": "rhods-operator.3.5.0-ea.2",
                "conditions": [{"type": "CatalogSourcesUnhealthy", "status": "False"}],
            }
        }
        with patch.object(iav, "ensure_operatorgroup_bundle_unpack_annotations"):
            with patch.object(
                iav,
                "oc_run",
                return_value=type("R", (), {"returncode": 0, "stdout": json.dumps(sub)})(),
            ):
                self.assertTrue(
                    iav.wait_subscription_bundle_unpacked("rhods-operator", "redhat-ods-operator", 100.0)
                )

    def test_subscription_bundle_unpack_pending_when_starting_csv_unresolved(self) -> None:
        sub = {
            "spec": {"startingCSV": "rhods-operator.3.6.0-ea.1"},
            "status": {"conditions": [{"type": "CatalogSourcesUnhealthy", "status": "False"}]},
        }
        with patch.object(
            iav,
            "oc_run",
            return_value=type("R", (), {"returncode": 0, "stdout": json.dumps(sub)})(),
        ):
            self.assertTrue(iav.subscription_bundle_unpack_pending("rhods-operator", "redhat-ods-operator"))
            self.assertFalse(iav.subscription_bundle_unpack_in_progress("rhods-operator", "redhat-ods-operator"))

    def test_job_looks_like_bundle_unpack(self) -> None:
        job = {
            "spec": {
                "template": {
                    "spec": {
                        "containers": [
                            {"name": "extract"},
                            {
                                "name": "pull",
                                "env": [
                                    {
                                        "name": "CONTAINER_IMAGE",
                                        "value": "registry.redhat.io/rhoai/odh-operator-bundle@sha256:abc",
                                    }
                                ],
                            },
                        ]
                    }
                }
            }
        }
        self.assertTrue(iav._job_looks_like_bundle_unpack(job))
        self.assertFalse(iav._job_looks_like_bundle_unpack({"spec": {"template": {"spec": {"containers": [{"name": "app"}]}}}}))

    def test_delete_failed_olm_bundle_unpack_jobs(self) -> None:
        jobs = {
            "items": [
                {
                    "metadata": {"name": "unpack-failed"},
                    "status": {"failed": 1},
                    "spec": {
                        "template": {
                            "spec": {
                                "containers": [
                                    {"name": "extract"},
                                    {"name": "pull"},
                                ]
                            }
                        }
                    },
                },
                {
                    "metadata": {"name": "other-failed"},
                    "status": {"failed": 1},
                    "spec": {"template": {"spec": {"containers": [{"name": "app"}]}}},
                },
            ]
        }
        calls: list[list[str]] = []

        def _oc(args: list[str], **_kwargs: object) -> object:
            calls.append(list(args))
            if args[:2] == ["get", "jobs"]:
                return type("R", (), {"returncode": 0, "stdout": json.dumps(jobs)})()
            return type("R", (), {"returncode": 0, "stdout": ""})()

        with patch.object(iav, "oc_run", side_effect=_oc):
            self.assertEqual(iav.delete_failed_olm_bundle_unpack_jobs(), 1)
        delete_jobs = [c for c in calls if c[:2] == ["delete", "job"]]
        self.assertEqual(len(delete_jobs), 1)
        self.assertEqual(delete_jobs[0][2], "unpack-failed")

    def test_delete_active_olm_bundle_unpack_jobs_when_requested(self) -> None:
        jobs = {
            "items": [
                {
                    "metadata": {"name": "unpack-running"},
                    "status": {"active": 1},
                    "spec": {
                        "template": {
                            "spec": {
                                "containers": [
                                    {"name": "extract"},
                                    {"name": "pull"},
                                ]
                            }
                        }
                    },
                },
            ]
        }
        calls: list[list[str]] = []

        def _oc(args: list[str], **_kwargs: object) -> object:
            calls.append(list(args))
            if args[:2] == ["get", "jobs"]:
                return type("R", (), {"returncode": 0, "stdout": json.dumps(jobs)})()
            return type("R", (), {"returncode": 0, "stdout": ""})()

        with patch.object(iav, "oc_run", side_effect=_oc):
            self.assertEqual(iav.delete_failed_olm_bundle_unpack_jobs(), 0)
            self.assertEqual(iav.delete_failed_olm_bundle_unpack_jobs(include_active=True), 1)
        delete_jobs = [c for c in calls if c[:2] == ["delete", "job"]]
        self.assertEqual(len(delete_jobs), 1)
        self.assertEqual(delete_jobs[0][2], "unpack-running")

    def test_count_olm_bundle_unpack_jobs_ignores_terminal_success(self) -> None:
        jobs = {
            "items": [
                {
                    "metadata": {"name": "unpack-done"},
                    "status": {"succeeded": 1, "active": 0},
                    "spec": {
                        "completions": 1,
                        "template": {
                            "spec": {
                                "containers": [{"name": "extract"}, {"name": "pull"}],
                            }
                        },
                    },
                },
                {
                    "metadata": {"name": "unpack-running"},
                    "status": {"active": 1},
                    "spec": {
                        "template": {
                            "spec": {
                                "containers": [{"name": "extract"}, {"name": "pull"}],
                            }
                        },
                    },
                },
            ]
        }

        with patch.object(
            iav,
            "oc_run",
            return_value=type("R", (), {"returncode": 0, "stdout": json.dumps(jobs)})(),
        ):
            self.assertEqual(
                iav.count_olm_bundle_unpack_jobs(include_active=True, operator_name=None),
                1,
            )

    def test_require_csv_rejects_other_rhoai_stream(self) -> None:
        with patch.dict("os.environ", {"RHOAI_VERSION": "3.5-ea.2"}, clear=False):
            with self.assertRaises(SystemExit):
                iav.require_packagemanifest_csv_matches_requested("rhods-operator.3.6.0-ea.1")

    def test_require_csv_accepts_matching_ea_stream(self) -> None:
        with patch.dict("os.environ", {"RHOAI_VERSION": "3.5-ea.2"}, clear=False):
            iav.require_packagemanifest_csv_matches_requested("rhods-operator.3.5.0-ea.2")

    def test_require_csv_accepts_36_shorthand_on_ea_head(self) -> None:
        with patch.dict("os.environ", {"RHOAI_VERSION": "3.6"}, clear=False):
            iav.require_packagemanifest_csv_matches_requested("rhods-operator.3.6.0-ea.1")

    def test_wait_recovers_deadline_exceeded(self) -> None:
        failed = {
            "status": {
                "conditions": [
                    {
                        "type": "BundleUnpackFailed",
                        "status": "True",
                        "message": "bundle unpacking failed. Reason: DeadlineExceeded",
                    }
                ]
            }
        }
        states = {"n": 0}

        def _failed(_: str, __: str) -> str | None:
            states["n"] += 1
            return (
                "bundle unpacking failed. Reason: DeadlineExceeded"
                if states["n"] == 1
                else None
            )

        with patch.object(iav, "ensure_operatorgroup_bundle_unpack_annotations"):
            with patch.object(iav, "oc_run", return_value=type("R", (), {"returncode": 0, "stdout": "{}"})()):
                with patch.object(iav, "subscription_bundle_unpack_failed", side_effect=_failed):
                    with patch.object(iav, "subscription_bundle_unpack_in_progress", return_value=False):
                        with patch.object(
                            iav,
                            "recover_bundle_unpack_deadline_exceeded",
                            return_value=1,
                        ) as recover:
                            self.assertTrue(
                                iav.wait_subscription_bundle_unpacked(
                                    "rhods-operator", "redhat-ods-operator", time.time() + 30
                                )
                            )
                            recover.assert_called_once()

    def test_subscription_status_last_updated_parses_json(self) -> None:
        doc = {"status": {"lastUpdated": "2026-09-25T05:30:45Z"}}
        with patch.object(
            iav,
            "oc_run",
            return_value=type("R", (), {"returncode": 0, "stdout": json.dumps(doc)})(),
        ):
            self.assertEqual(
                iav._subscription_status_last_updated("rhods-operator", "redhat-ods-operator"),
                "2026-09-25T05:30:45Z",
            )

    def test_recover_returns_deleted_job_count(self) -> None:
        with patch.object(iav, "delete_pods_for_bundle_unpack_job"):
            with patch.object(iav, "_list_non_terminal_bundle_unpack_job_names", return_value=[]):
                with patch.object(iav, "delete_failed_olm_bundle_unpack_jobs", return_value=2):
                    with patch.object(iav, "ensure_operatorgroup_bundle_unpack_annotations"):
                        with patch.object(
                            iav,
                            "oc_run",
                            return_value=type("R", (), {"returncode": 0, "stdout": ""})(),
                        ):
                            self.assertEqual(
                                iav.recover_bundle_unpack_deadline_exceeded(
                                    "rhods-operator", "redhat-ods-operator"
                                ),
                                2,
                            )

    def test_bundle_unpack_job_pod_churn_detected(self) -> None:
        with patch.object(iav, "count_completed_pods_for_bundle_unpack_job", return_value=10):
            self.assertTrue(iav.bundle_unpack_job_pod_churn_detected("abc123"))

    def test_bundle_unpack_job_pod_churn_below_threshold(self) -> None:
        with patch.object(iav, "count_completed_pods_for_bundle_unpack_job", return_value=3):
            self.assertFalse(iav.bundle_unpack_job_pod_churn_detected("abc123"))

    def test_try_recover_kicks_when_no_jobs_deleted(self) -> None:
        manifest = Path("/tmp/install-rhods-operator.yaml")
        states = {"n": 0}

        def _failed(_: str, __: str) -> str | None:
            states["n"] += 1
            return (
                "bundle unpacking failed. Reason: DeadlineExceeded"
                if states["n"] == 1
                else None
            )

        with patch.object(iav, "ensure_operatorgroup_bundle_unpack_annotations"):
            with patch.object(
                iav,
                "oc_run",
                return_value=type("R", (), {"returncode": 0, "stdout": "{}"})(),
            ):
                with patch.object(iav, "subscription_bundle_unpack_failed", side_effect=_failed):
                    with patch.object(
                        iav, "subscription_bundle_unpack_in_progress", return_value=False
                    ):
                        with patch.object(
                            iav, "recover_bundle_unpack_deadline_exceeded", return_value=0
                        ):
                            with patch.object(iav, "kick_subscription_bundle_unpack") as kick:
                                self.assertTrue(
                                    iav.wait_subscription_bundle_unpacked(
                                        "rhods-operator",
                                        "redhat-ods-operator",
                                        time.time() + 30,
                                        subscription_manifest=manifest,
                                    )
                                )
                                kick.assert_called_once()


class IdmsMirrorTest(unittest.TestCase):
    def test_idms_has_rhoai_mirror(self) -> None:
        self.assertTrue(
            iav.idms_has_rhoai_mirror(
                {"imageDigestMirrors": [{"source": iav.RHOAI_IDMS_SOURCE, "mirrors": [iav.RHOAI_IDMS_MIRROR]}]}
            )
        )
        self.assertFalse(iav.idms_has_rhoai_mirror({"imageDigestMirrors": []}))

    def test_ensure_rhoai_idms_mirror_skips_when_present(self) -> None:
        listed = {
            "items": [
                {
                    "spec": {
                        "imageDigestMirrors": [
                            {"source": iav.RHOAI_IDMS_SOURCE, "mirrors": [iav.RHOAI_IDMS_MIRROR]}
                        ]
                    }
                }
            ]
        }
        with patch.object(iav, "oc_run", return_value=type("R", (), {"returncode": 0, "stdout": json.dumps(listed)})()):
            iav.ensure_rhoai_idms_mirror()

    def test_ensure_rhoai_idms_mirror_patches_cluster(self) -> None:
        calls: list[list[str]] = []

        def fake_oc(args: list[str], **kwargs: object) -> object:
            calls.append(args)
            if args[:3] == ["get", "imagedigestmirrorset", "-o"]:
                return type("R", (), {"returncode": 0, "stdout": json.dumps({"items": []})})()
            if args[:3] == ["get", "imagedigestmirrorset", "cluster"]:
                return type(
                    "R",
                    (),
                    {"returncode": 0, "stdout": json.dumps({"spec": {"imageDigestMirrors": []}})},
                )()
            return type("R", (), {"returncode": 0, "stdout": ""})()

        with patch.object(iav, "oc_run", side_effect=fake_oc):
            iav.ensure_rhoai_idms_mirror()
        self.assertTrue(any(c[:2] == ["patch", "imagedigestmirrorset"] for c in calls))


class BundleUnpackEphcDefaultsTest(unittest.TestCase):
    def test_ephc_job_timeout_default(self) -> None:
        with patch("install.gateway_config.cluster_source_is_ephc", return_value=True):
            self.assertEqual(iav.default_bundle_unpack_job_timeout(), "45m")

    def test_external_job_timeout_default(self) -> None:
        with patch("install.gateway_config.cluster_source_is_ephc", return_value=False):
            self.assertEqual(iav.default_bundle_unpack_job_timeout(), "20m")

    def test_patch_manifest_operatorgroup_annotations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "install.yaml"
            manifest.write_text(
                "apiVersion: operators.coreos.com/v1\n"
                "kind: OperatorGroup\n"
                "metadata:\n"
                "  name: rhods-operator-group\n"
                "spec:\n"
                "  targetNamespaces:\n"
                "  - redhat-ods-operator\n",
                encoding="utf-8",
            )
            with patch("install.gateway_config.cluster_source_is_ephc", return_value=True):
                iav.patch_manifest_operatorgroup_bundle_unpack(manifest)
            text = manifest.read_text(encoding="utf-8")
            self.assertIn('operatorframework.io/bundle-unpack-timeout: "45m"', text)
            self.assertIn('operatorframework.io/bundle-unpack-min-retry-interval: "3m"', text)
