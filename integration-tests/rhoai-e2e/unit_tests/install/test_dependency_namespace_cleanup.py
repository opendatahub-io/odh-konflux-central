"""Unit tests for dependency operator namespace pre-cleanup."""

from __future__ import annotations

import unittest
from unittest.mock import ANY, patch

from install.dependency_namespace_cleanup import cleanup_dependency_namespaces


class DependencyNamespaceCleanupTest(unittest.TestCase):
    @patch("install.dependency_namespace_cleanup.unblock_terminating_namespace")
    @patch("install.dependency_namespace_cleanup.oc_run_nonfatal")
    @patch("install.dependency_namespace_cleanup.list_cluster_namespace_names")
    @patch("install.dependency_namespace_cleanup.time.sleep")
    def test_deletes_dependency_namespaces_and_unblocks_stuck(
        self, _sleep, list_names, oc_run_nonfatal, unblock
    ) -> None:
        list_names.return_value = [
            "kuadrant-system",
            "openshift-kueue-operator",
            "agent-sandbox-system",
            "default",
        ]
        phases = iter(["Terminating", "Terminating", None, "Terminating", "Terminating"])

        def _oc_run(args, **kwargs):
            if args[0] == "delete":
                self.assertEqual(args[1], "namespace")
                self.assertEqual(
                    set(args[2:-2]),
                    {"kuadrant-system", "openshift-kueue-operator", "agent-sandbox-system"},
                )
                self.assertEqual(args[-2:], ["--ignore-not-found", "--wait=false"])
                return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
            if "jsonpath" in " ".join(args):
                return type(
                    "R",
                    (),
                    {"returncode": 0, "stdout": next(phases, "Terminating") or "", "stderr": ""},
                )()
            raise AssertionError(f"unexpected oc_run args: {args}")

        oc_run_nonfatal.side_effect = _oc_run

        cleanup_dependency_namespaces()

        list_names.assert_called_once_with(oc=oc_run_nonfatal)
        unblock.assert_any_call("kuadrant-system", oc=ANY)
        unblock.assert_any_call("openshift-kueue-operator", oc=ANY)
        unblock.assert_any_call("agent-sandbox-system", oc=ANY)

    @patch("install.dependency_namespace_cleanup.list_cluster_namespace_names")
    def test_skips_when_disabled(self, list_names) -> None:
        with patch.dict("os.environ", {"CLEANUP_DEPENDENCY_NAMESPACES": "0"}, clear=False):
            cleanup_dependency_namespaces()
        list_names.assert_not_called()

    @patch("install.dependency_namespace_cleanup.list_cluster_namespace_names")
    def test_no_dependency_namespaces_is_noop(self, list_names) -> None:
        list_names.return_value = ["default", "redhat-ods-applications"]
        cleanup_dependency_namespaces()


if __name__ == "__main__":
    unittest.main()
