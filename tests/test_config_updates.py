"""The config.json changes behind the battery settings (aiopytedapi.config_updates).

The reserve scaling cases are ported from pypowerwall v0.25.0's
tests/unit/test_powerwall_core.py (MIT, Jason A. Cox).
"""

from __future__ import annotations

from typing import Any

import pytest

from aiopytedapi import config_updates as cu
from aiopytedapi import readings as rd


class TestReserve:
    def test_app_scale_to_raw(self) -> None:
        assert cu.reserve_updates(25) == {"site_info.backup_reserve_percent": pytest.approx(28.75)}

    def test_zero_is_the_hidden_five(self) -> None:
        assert cu.reserve_updates(0) == {"site_info.backup_reserve_percent": 5.0}

    def test_full(self) -> None:
        updates = cu.reserve_updates(100.0)
        assert updates == {"site_info.backup_reserve_percent": 100.0}
        assert isinstance(updates[cu.RESERVE_PATH], float)

    @pytest.mark.parametrize("level", [0, 20, 33.3, 80, 100])
    def test_round_trip_with_get_reserve(self, level: float) -> None:
        cfg = {"site_info": {"backup_reserve_percent": cu.reserve_updates(level)[cu.RESERVE_PATH]}}
        assert rd.get_reserve(cfg) == pytest.approx(level)

    @pytest.mark.parametrize("level", [-1, 100.01, 150, float("nan"), float("inf"), 10**400])
    def test_out_of_range(self, level: float) -> None:
        with pytest.raises(ValueError, match="range of 0 to 100"):
            cu.reserve_updates(level)

    @pytest.mark.parametrize("level", [None, "20", True, [20]])
    def test_not_a_number(self, level: Any) -> None:
        with pytest.raises(ValueError, match="must be a number"):
            cu.reserve_updates(level)


class TestMode:
    @pytest.mark.parametrize("mode", cu.OPERATION_MODES)
    def test_valid(self, mode: str) -> None:
        assert cu.mode_updates(mode) == {"default_real_mode": mode}

    @pytest.mark.parametrize("mode", ["", "Backup", "time_of_use", None, 1])
    def test_invalid(self, mode: Any) -> None:
        with pytest.raises(ValueError, match="mode"):
            cu.mode_updates(mode)


class TestOperation:
    def test_both(self) -> None:
        assert cu.operation_updates(level=20, mode="backup") == {
            "site_info.backup_reserve_percent": 24.0,
            "default_real_mode": "backup",
        }

    def test_mode_only_omits_reserve(self) -> None:
        assert cu.operation_updates(mode="backup") == {"default_real_mode": "backup"}

    def test_reserve_only_omits_mode(self) -> None:
        assert cu.operation_updates(level=40) == {"site_info.backup_reserve_percent": 43.0}

    def test_explicit_zero_level(self) -> None:
        updates = cu.operation_updates(level=0, mode="autonomous")
        assert updates[cu.RESERVE_PATH] == 5.0
        assert updates[cu.MODE_PATH] == "autonomous"

    def test_nothing_to_set(self) -> None:
        with pytest.raises(ValueError, match="No operation"):
            cu.operation_updates()

    def test_invalid_parts(self) -> None:
        with pytest.raises(ValueError, match="range of 0 to 100"):
            cu.operation_updates(level=150, mode="backup")
        with pytest.raises(ValueError, match="mode"):
            cu.operation_updates(level=20, mode="")

    def test_result(self) -> None:
        assert cu.operation_result(cu.operation_updates(level=20, mode="backup")) == {
            "set_backup_reserve_percent": {
                "backup_reserve_percent": 24.0,
                "result": {"response": {"Message": "Backup reserve updated", "Code": 200}},
            },
            "set_operation": {
                "real_mode": "backup",
                "result": {"response": {"Message": "Operation mode updated", "Code": 200}},
            },
        }
        assert list(cu.operation_result(cu.mode_updates("backup"))) == ["set_operation"]
        assert list(cu.operation_result(cu.reserve_updates(20))) == ["set_backup_reserve_percent"]
        assert cu.operation_result({}) == {}


class TestGridSettings:
    @pytest.mark.parametrize(("enabled", "stored"), [(True, False), (False, True)])
    def test_grid_charging(self, enabled: bool, stored: bool) -> None:
        updates = cu.grid_charging_updates(enabled)
        assert updates == {"site_info.disallow_charge_from_grid_with_solar_installed": stored}
        assert rd.get_grid_charging({"site_info": {cu.GRID_CHARGING_PATH.split(".")[1]: stored}}) is enabled

    @pytest.mark.parametrize("enabled", [None, 0, 1, "off", "true"])
    def test_grid_charging_needs_a_bool(self, enabled: Any) -> None:
        with pytest.raises(ValueError, match="True or False"):
            cu.grid_charging_updates(enabled)

    @pytest.mark.parametrize("mode", cu.GRID_EXPORT_MODES)
    def test_grid_export(self, mode: str) -> None:
        assert cu.grid_export_updates(mode) == {"site_info.customer_preferred_export_rule": mode}

    @pytest.mark.parametrize("mode", ["", "solar_only", None])
    def test_grid_export_invalid(self, mode: Any) -> None:
        with pytest.raises(ValueError, match="mode"):
            cu.grid_export_updates(mode)

    def test_mode_lists_match_the_integration(self) -> None:
        assert cu.OPERATION_MODES == ("self_consumption", "backup", "autonomous")
        assert cu.GRID_EXPORT_MODES == ("battery_ok", "pv_only", "never")


class TestTouStrategy:
    def test_written_as_given_without_whitespace(self) -> None:
        assert cu.tou_strategy_updates("economic") == {"strategy.TOU_mode": "economic"}
        assert cu.tou_strategy_updates("  balanced\n") == {cu.TOU_STRATEGY_PATH: "balanced"}

    @pytest.mark.parametrize("strategy", ["", "   ", "\t\n", None, 5, b"economic"])
    def test_invalid(self, strategy: Any) -> None:
        with pytest.raises(ValueError, match="strategy"):
            cu.tou_strategy_updates(strategy)


class TestSolarCurtailment:
    @pytest.mark.parametrize("enabled", [True, False])
    def test_bool(self, enabled: bool) -> None:
        assert cu.solar_curtailment_updates(enabled) == {"site_info.on_grid_solar_curtailment_enabled": enabled}

    @pytest.mark.parametrize("enabled", [0, 1, "true", None])
    def test_only_a_real_bool(self, enabled: Any) -> None:
        with pytest.raises(ValueError, match="True or False"):
            cu.solar_curtailment_updates(enabled)


def test_captured_paths_are_the_six_settings() -> None:
    assert cu.CAPTURED_PATHS == (
        cu.RESERVE_PATH,
        cu.MODE_PATH,
        cu.GRID_CHARGING_PATH,
        cu.GRID_EXPORT_PATH,
        cu.TOU_STRATEGY_PATH,
        cu.SOLAR_CURTAILMENT_PATH,
    )
