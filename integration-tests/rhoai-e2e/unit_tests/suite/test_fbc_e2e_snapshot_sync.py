"""Unit tests for FBC override Snapshot sync planning."""

from __future__ import annotations

import json
import unittest

from suite.constants import (
    LABEL_KONFLUX_APPLICATION,
    LABEL_KONFLUX_COMPONENT,
    LABEL_SNAPSHOT_TYPE,
    SNAPSHOT_TYPE_OVERRIDE,
)
from suite.fbc_e2e_snapshot_sync import (
    FBC_SNAPSHOT_CONTEXT_COMPONENT,
    FBC_SNAPSHOT_CONTEXT_OVERRIDE,
    build_fbc_override_snapshot_json,
    build_fbc_snapshot_json,
    fbc_e2e_sync_state_cluster_id,
    fbc_sync_exit_code,
    is_fbc_e2e_override_snapshot,
    parse_fbc_snapshot_context,
    parse_fbc_sync_slices,
    plan_fbc_e2e_snapshot_sync,
)
from suite.rh_nightly_auto_trigger import build_override_snapshot_labels


class _Resolver:
    def __init__(self, images: dict[str, str]) -> None:
        self._images = images

    def latest_named_component_image_on_application(
        self,
        namespace: str,
        app_name: str,
        component_name: str,
        image_pattern: str,
        *,
        required_catalog_line: str = "",
        snapshot_walk: int = 0,
        exclude_snapshot=None,
    ) -> tuple[str, str, dict | None]:
        _ = namespace, app_name, image_pattern, required_catalog_line, snapshot_walk, exclude_snapshot
        img = self._images.get(component_name, "")
        return ("2026-01-01T00:00:00Z", img, None) if img else ("", "", None)


class TestFbcE2eSnapshotSync(unittest.TestCase):
    def test_parse_slices_default(self) -> None:
        self.assertEqual(parse_fbc_sync_slices(""), ["50"])
        self.assertEqual(
            parse_fbc_sync_slices("", snapshot_context="component"), ["420", "421", "422"]
        )

    def test_parse_slices_422_only(self) -> None:
        self.assertEqual(parse_fbc_sync_slices("422"), ["422"])

    def test_parse_slices_ocp50(self) -> None:
        self.assertEqual(parse_fbc_sync_slices("50"), ["50"])
        self.assertNotIn("50", parse_fbc_sync_slices("", snapshot_context="component"))

    def test_parse_snapshot_context_default_and_component(self) -> None:
        self.assertEqual(parse_fbc_snapshot_context(""), FBC_SNAPSHOT_CONTEXT_OVERRIDE)
        self.assertEqual(parse_fbc_snapshot_context("component"), FBC_SNAPSHOT_CONTEXT_COMPONENT)

    def test_parse_snapshot_context_rejects_unknown(self) -> None:
        with self.assertRaises(ValueError):
            parse_fbc_snapshot_context("both")

    def test_sync_state_cluster_id_includes_namespace(self) -> None:
        self.assertEqual(
            fbc_e2e_sync_state_cluster_id("rhoai-tenant"),
            "fbc-e2e-sync:rhoai-tenant:override",
        )
        self.assertEqual(
            fbc_e2e_sync_state_cluster_id("rhoai-tenant", FBC_SNAPSHOT_CONTEXT_COMPONENT),
            "fbc-e2e-sync:rhoai-tenant:component",
        )

    def test_is_fbc_e2e_override_snapshot_by_label(self) -> None:
        snap = {
            "metadata": {
                "name": "rhoai-e2e-fbc-420-abc",
                "labels": {"test.appstudio.openshift.io/type": "override"},
            }
        }
        self.assertTrue(is_fbc_e2e_override_snapshot(snap))

    def test_override_labels(self) -> None:
        labels = build_override_snapshot_labels(
            application="rhoai-fbc-fragment-ocp-422",
            fbc_component="rhoai-fbc-fragment-ocp-422",
        )
        self.assertEqual(labels[LABEL_SNAPSHOT_TYPE], SNAPSHOT_TYPE_OVERRIDE)
        self.assertEqual(labels[LABEL_KONFLUX_COMPONENT], "rhoai-fbc-fragment-ocp-422")

    def test_plan_skips_unchanged_digest(self) -> None:
        image = "quay.io/rhoai/rhoai-fbc-fragment@sha256:abc"
        state = {
            "fbc-e2e-sync:rhoai-tenant:override:rhoai-fbc-fragment-ocp-420": {"digest": "abc"}
        }
        resolver = _Resolver({"rhoai-fbc-fragment-ocp-420": image})
        plans = plan_fbc_e2e_snapshot_sync(
            resolver=resolver,
            namespace="rhoai-tenant",
            slices=["420"],
            state=state,
            min_rhoai="3.5",
            force=False,
        )
        self.assertEqual(plans[0]["action"], "skip")

    def test_plan_dedupe_is_context_aware(self) -> None:
        image = "quay.io/rhoai/rhoai-fbc-fragment@sha256:abc"
        state = {
            "fbc-e2e-sync:rhoai-tenant:override:rhoai-fbc-fragment-ocp-422": {"digest": "abc"}
        }
        resolver = _Resolver({"rhoai-fbc-fragment-ocp-422": image})
        override_plans = plan_fbc_e2e_snapshot_sync(
            resolver=resolver,
            namespace="rhoai-tenant",
            slices=["422"],
            state=state,
            min_rhoai="3.5",
            force=False,
            snapshot_context=FBC_SNAPSHOT_CONTEXT_OVERRIDE,
        )
        self.assertEqual(override_plans[0]["action"], "skip")
        component_plans = plan_fbc_e2e_snapshot_sync(
            resolver=resolver,
            namespace="rhoai-tenant",
            slices=["422"],
            state=state,
            min_rhoai="3.5",
            force=False,
            snapshot_context=FBC_SNAPSHOT_CONTEXT_COMPONENT,
        )
        self.assertEqual(component_plans[0]["action"], "trigger")
        reverse_state = {
            "fbc-e2e-sync:rhoai-tenant:component:rhoai-fbc-fragment-ocp-422": {"digest": "abc"}
        }
        override_after_component = plan_fbc_e2e_snapshot_sync(
            resolver=resolver,
            namespace="rhoai-tenant",
            slices=["422"],
            state=reverse_state,
            min_rhoai="3.5",
            force=False,
            snapshot_context=FBC_SNAPSHOT_CONTEXT_OVERRIDE,
        )
        self.assertEqual(override_after_component[0]["action"], "trigger")

    def test_plan_migrates_legacy_override_state(self) -> None:
        image = "quay.io/rhoai/rhoai-fbc-fragment@sha256:abc"
        legacy_state = {
            "fbc-e2e-sync:rhoai-tenant:rhoai-fbc-fragment-ocp-422": {"digest": "abc"}
        }
        plans = plan_fbc_e2e_snapshot_sync(
            resolver=_Resolver({"rhoai-fbc-fragment-ocp-422": image}),
            namespace="rhoai-tenant",
            slices=["422"],
            state=legacy_state,
            min_rhoai="3.5",
            force=False,
            snapshot_context=FBC_SNAPSHOT_CONTEXT_OVERRIDE,
        )
        self.assertEqual(plans[0]["action"], "skip")
        self.assertIn(
            "fbc-e2e-sync:rhoai-tenant:override:rhoai-fbc-fragment-ocp-422", legacy_state
        )

    def test_plan_resolver_failure_is_fail_not_skip(self) -> None:
        resolver = _Resolver({})
        plans = plan_fbc_e2e_snapshot_sync(
            resolver=resolver,
            namespace="rhoai-tenant",
            slices=["420"],
            state={},
            min_rhoai="3.5",
            force=False,
        )
        self.assertEqual(plans[0]["action"], "fail")
        self.assertEqual(fbc_sync_exit_code(plans, triggered=0), 1)

    def test_exit_code_all_digest_skip(self) -> None:
        image = "quay.io/rhoai/rhoai-fbc-fragment@sha256:abc"
        state = {
            "fbc-e2e-sync:rhoai-tenant:override:rhoai-fbc-fragment-ocp-420": {"digest": "abc"}
        }
        resolver = _Resolver({"rhoai-fbc-fragment-ocp-420": image})
        plans = plan_fbc_e2e_snapshot_sync(
            resolver=resolver,
            namespace="rhoai-tenant",
            slices=["420"],
            state=state,
            min_rhoai="3.5",
            force=False,
        )
        self.assertEqual(plans[0]["action"], "skip")
        self.assertEqual(fbc_sync_exit_code(plans, triggered=0), 0)

    def test_build_override_snapshot_json(self) -> None:
        body = build_fbc_override_snapshot_json(
            namespace="rhoai-tenant",
            application="rhoai-fbc-fragment-ocp-420",
            fbc_component="rhoai-fbc-fragment-ocp-420",
            fbc_image="quay.io/rhoai/rhoai-fbc-fragment@sha256:abc",
            labels={},
            annotations={"rhoai-e2e.trigger-type": "rh-nightly-auto"},
            git_url="https://github.com/opendatahub-io/odh-konflux-central.git",
            git_revision="main",
        )
        doc = json.loads(body)
        self.assertEqual(doc["metadata"]["labels"][LABEL_SNAPSHOT_TYPE], SNAPSHOT_TYPE_OVERRIDE)

    def test_build_component_snapshot_json_omits_override_label(self) -> None:
        body = build_fbc_snapshot_json(
            namespace="rhoai-tenant",
            application="rhoai-fbc-fragment-ocp-420",
            fbc_component="rhoai-fbc-fragment-ocp-420",
            fbc_image="quay.io/rhoai/rhoai-fbc-fragment@sha256:abc",
            labels={"appstudio.openshift.io/application": "rhoai-fbc-fragment-ocp-420"},
            annotations={"rhoai-e2e.trigger-type": "rh-nightly-auto"},
            git_url="https://github.com/opendatahub-io/odh-konflux-central.git",
            git_revision="main",
            snapshot_context=FBC_SNAPSHOT_CONTEXT_COMPONENT,
        )
        doc = json.loads(body)
        self.assertNotIn(LABEL_SNAPSHOT_TYPE, doc["metadata"]["labels"])
        self.assertEqual(
            doc["spec"]["components"][0]["name"], "rhoai-fbc-fragment-ocp-420"
        )
        self.assertEqual(
            doc["metadata"]["labels"][LABEL_KONFLUX_APPLICATION],
            "rhoai-fbc-fragment-ocp-420",
        )
        self.assertEqual(
            doc["metadata"]["labels"][LABEL_KONFLUX_COMPONENT],
            "rhoai-fbc-fragment-ocp-420",
        )


if __name__ == "__main__":
    unittest.main()
