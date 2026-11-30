"""_resync_maas_smoke_after_global_prep gates on DSC spec, not only smoke readiness."""

from __future__ import annotations

from unittest.mock import patch

from runners.component_prereqs import _resync_maas_smoke_after_global_prep


def _run(*, mas_state: str, parent_state: str, acceptable: bool):
    with (
        patch("runners.component_prereqs._ensure_dsc_managed_for_component"),
        patch(
            "runners.component_prereqs._dsc_models_as_service_management_state",
            return_value=mas_state,
        ),
        patch("runners.component_prereqs.maas_parent_component_key", return_value="aigateway"),
        patch("runners.component_prereqs.maas_parent_management_state", return_value=parent_state),
        patch("runners.component_prereqs.maas_submodule_json_path_label", return_value="modelsAsAService"),
        patch(
            "components.maas_billing.common.maas_smoke_acceptable_for_run",
            return_value=(acceptable, "ready" if acceptable else "not ready"),
        ),
        patch("install.dsc_install.ensure_dsc_models_as_service") as resync,
        patch("components.maas_billing.database.ensure_maas_database"),
        patch("components.maas_billing.wait._wait_for_maas_smoke_ready"),
        patch("components.maas_billing.timeouts.maas_resync_timeout_sec", return_value=1),
    ):
        ok = _resync_maas_smoke_after_global_prep("maas_billing")
    return ok, resync


def test_skips_when_spec_managed_and_smoke_acceptable() -> None:
    ok, resync = _run(mas_state="Managed", parent_state="Managed", acceptable=True)

    assert ok is True
    resync.assert_not_called()


def test_resyncs_when_submodule_not_managed_even_if_smoke_acceptable() -> None:
    ok, resync = _run(mas_state="Removed", parent_state="Managed", acceptable=True)

    assert ok is True
    resync.assert_called_once_with(wait_for_aigateway=False)


def test_resyncs_when_parent_removed_even_if_submodule_managed() -> None:
    ok, resync = _run(mas_state="Managed", parent_state="Removed", acceptable=True)

    assert ok is True
    resync.assert_called_once_with(wait_for_aigateway=False)


def test_resyncs_when_smoke_not_acceptable() -> None:
    ok, resync = _run(mas_state="Managed", parent_state="Managed", acceptable=False)

    assert ok is True
    resync.assert_called_once_with(wait_for_aigateway=False)


def test_resyncs_when_parent_state_unreadable() -> None:
    """An unreadable parent probe is not proof of repair, so resync instead of skipping."""
    ok, resync = _run(mas_state="Managed", parent_state="", acceptable=True)

    assert ok is True
    resync.assert_called_once_with(wait_for_aigateway=False)


def test_skips_when_parent_and_child_spec_managed() -> None:
    ok, resync = _run(mas_state="Managed", parent_state="Managed", acceptable=True)

    assert ok is True
    resync.assert_not_called()
