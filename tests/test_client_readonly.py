"""TedapiClient's read-only checks (internet check, Wi-Fi scan, cellular
info, update check) and the Wall Connector readings, against a fake
transport."""

from __future__ import annotations

import pytest

from aiopytedapi import (
    CellularInfo,
    NotRoutableError,
    NotSupportedError,
    TedapiClient,
    UnexpectedResponseError,
    WallConnectorLifetimeStats,
    WifiNetwork,
)
from aiopytedapi._proto import tedapi_pb2 as pb

from .conftest import DIN, FakeTransport, error_answer
from .test_client import READ_PREFIX, answer_with

WC_DIN = "1529455-02-D--WC000001"


# ── Internet check ──────────────────────────────────────────────────


async def test_internet_status() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        response = envelope.common.check_internet_response
        response.wifi.enabled = True
        response.wifi.active_route = True
        response.wifi.connectivity_status.connected_internet = True
        response.wifi.connectivity_status.connected_tesla = True
        response.gsm.enabled = True

    transport = FakeTransport(answer_with(build), signed=False)
    status = await TedapiClient(transport).get_internet_status()

    # common (field 4) > check_internet_request (field 30), empty.
    assert transport.sent[0].SerializeToString().hex() == READ_PREFIX + "2203f20100"
    assert status.interfaces == ["wifi", "gsm"]
    assert status.active == "wifi"
    assert status.wifi is not None and status.wifi.connected_internet and status.wifi.connected_tesla
    assert status.gsm is not None and not status.gsm.connected_internet
    assert status.wifi_ssid is None and status.wifi_security_type is None


async def test_internet_status_not_supported_or_wrong_answer() -> None:
    with pytest.raises(NotSupportedError):
        await TedapiClient(FakeTransport(error_answer(12))).get_internet_status()
    wrong = answer_with(lambda e: e.common.get_networking_status_response.SetInParent())
    with pytest.raises(UnexpectedResponseError, match="check_internet_response"):
        await TedapiClient(FakeTransport(wrong)).get_internet_status()


# ── Wi-Fi scan ──────────────────────────────────────────────────────


async def test_scan_wifi_networks() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        networks = envelope.common.wifi_scan_response.wifi_networks
        new = networks.add(ssid="HomeNet", securityType=pb.WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL)
        new.rssi.value = -52
        new.rssi.signal_strength_percent.value = 74
        networks.add(ssid="Older", rssiValue=-80)
        networks.add(ssid="Open", securityType=pb.WIFI_NETWORK_SECURITY_TYPE_NONE)

    transport = FakeTransport(answer_with(build), answer_with(build), signed=False)
    client = TedapiClient(transport)
    found = await client.scan_wifi_networks()

    # common (field 4) > wifi_scan_request (field 10), empty.
    assert transport.sent[0].SerializeToString().hex() == READ_PREFIX + "22025200"
    assert found == [
        WifiNetwork("HomeNet", -52, 74, "WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL"),
        WifiNetwork("Older", -80, None, "WIFI_NETWORK_SECURITY_TYPE_INVALID"),
        WifiNetwork("Open", None, None, "WIFI_NETWORK_SECURITY_TYPE_NONE"),
    ]
    assert found[0].to_dict() == {
        "ssid": "HomeNet",
        "rssi": -52,
        "signal_strength_percent": 74,
        "security_type": "WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL",
    }

    await client.scan_wifi_networks(max_seconds=10, max_networks=20)
    request = transport.sent[1].common.wifi_scan_request
    assert (request.max_scan_duration_s, request.maximum_total_aps) == (10, 20)


@pytest.mark.parametrize(
    "kwargs", [{"max_seconds": 0}, {"max_seconds": 256}, {"max_networks": 2.5}, {"max_networks": True}]
)
async def test_scan_wifi_networks_rejects_bad_limits(kwargs: dict) -> None:  # type: ignore[type-arg]
    transport = FakeTransport()
    with pytest.raises(ValueError, match="integer from 1 to 255"):
        await TedapiClient(transport).scan_wifi_networks(**kwargs)
    assert transport.sent == []


# ── Cellular info ───────────────────────────────────────────────────


async def test_cellular_modem_info() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        response = envelope.common.get_cellular_info_response
        response.eid.value = "89049032000000000000000000000001"
        response.supported_profiles.extend([1, 3])

    transport = FakeTransport(
        answer_with(build), answer_with(lambda e: e.common.get_cellular_info_response.SetInParent())
    )
    client = TedapiClient(transport)
    info = await client.get_cellular_modem_info()

    # common (field 4) > get_cellular_info_request (field 24), empty.
    assert transport.sent[0].SerializeToString().hex() == READ_PREFIX + "2203c20100"
    assert info == CellularInfo("89049032000000000000000000000001", (1, 3))
    assert "8904" not in repr(info)
    assert info.to_dict() == {"eid": "89049032000000000000000000000001", "supported_profiles": [1, 3]}
    assert await client.get_cellular_modem_info() == CellularInfo()
    with pytest.raises(NotSupportedError):
        await TedapiClient(FakeTransport(error_answer(12))).get_cellular_modem_info()


# ── Update check ────────────────────────────────────────────────────


async def test_request_update_check_never_asks_for_a_download() -> None:
    transport = FakeTransport(answer_with(lambda e: e.common.check_for_update_response.SetInParent()))
    assert await TedapiClient(transport).request_update_check() is None

    # common (field 4) > check_for_update_request (field 14), with no
    # download_if_available.
    assert transport.sent[0].SerializeToString().hex() == READ_PREFIX + "22027200"
    assert transport.sent[0].common.check_for_update_request.download_if_available is False
    with pytest.raises(NotSupportedError):
        await TedapiClient(FakeTransport(error_answer(12))).request_update_check()


# ── Wall Connector ──────────────────────────────────────────────────


async def test_wall_connector_vitals() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        vitals = envelope.wc.get_vitals_response.vitals
        vitals.uptime_s = 86400
        vitals.contactor_closed = True
        vitals.vehicle_connected = True
        vitals.fault_status = pb.WC_FAULT_STATUS_STATE_CHARGING
        vitals.alerts.extend([7])
        vitals.instantaneous_power_watts.value = 7200.0
        vitals.instantaneous_line_current.value = 30.0
        vitals.ac_measurement_grid.voltage_vrms = 240.0
        vitals.ac_measurement_grid.frequency_hz = 50.0
        vitals.session_duration_s = 1800
        vitals.session_energy.energy_wh = 3600.0
        vitals.pcba_temp_c = 31.5
        vitals.handle_temp_c = 28.0
        vitals.mcu_temp_c = 35.0
        vitals.vin.value = "5YJ3E1EA0KF000001"

    transport = FakeTransport(answer_with(build), signed=False, routes_followers=True)
    vitals = await TedapiClient(transport).get_wall_connector_vitals(WC_DIN)

    assert transport.devices == [WC_DIN]
    # wc (field 6) > get_vitals_request (field 1), empty.
    assert transport.sent[0].SerializeToString().hex() == READ_PREFIX + "32020a00"
    assert vitals.uptime_seconds == 86400
    assert vitals.contactor_closed and vitals.vehicle_connected
    assert vitals.fault_status == "WC_FAULT_STATUS_STATE_CHARGING"
    assert vitals.alerts == (7,)
    assert (vitals.power_watts, vitals.line_current_amps) == (7200.0, 30.0)
    assert (vitals.grid_voltage, vitals.grid_frequency) == (240.0, 50.0)
    assert (vitals.session_seconds, vitals.session_energy_wh) == (1800, 3600.0)
    assert (vitals.pcba_temperature, vitals.handle_temperature, vitals.mcu_temperature) == (31.5, 28.0, 35.0)
    assert vitals.vin == "5YJ3E1EA0KF000001"
    assert "5YJ3" not in repr(vitals)
    assert vitals.raw["fault_status"] == "WC_FAULT_STATUS_STATE_CHARGING"
    assert vitals.raw["session_energy"] == {"energy_wh": 3600.0}


async def test_wall_connector_vitals_with_nothing_reported() -> None:
    answer = answer_with(lambda e: e.wc.get_vitals_response.SetInParent())
    vitals = await TedapiClient(FakeTransport(answer, routes_followers=True)).get_wall_connector_vitals(WC_DIN)
    assert vitals.power_watts is None and vitals.grid_voltage is None and vitals.session_energy_wh is None
    assert vitals.vin is None and vitals.raw == {}
    assert vitals.fault_status == "WC_FAULT_STATUS_STATE_INVALID"


async def test_wall_connector_lifetime_stats() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        stats = envelope.wc.get_lifetime_stats_response.lifetime_stats
        stats.uptime_s = 1_000_000
        stats.alert_count = 4
        stats.contactor_cycles = 120
        stats.contactor_cycles_loaded = 2
        stats.connector_cycles = 300
        stats.thermal_foldbacks = 1
        stats.avg_startup_temp_c = 22.5
        stats.charge_starts = 310
        stats.charging_time_s = 500_000
        stats.charging_energy.energy_wh = 2_500_000.0

    empty = answer_with(lambda e: e.wc.get_lifetime_stats_response.SetInParent())
    transport = FakeTransport(answer_with(build), empty, signed=False, routes_followers=True)
    client = TedapiClient(transport)
    stats = await client.get_wall_connector_lifetime_stats(WC_DIN)

    # wc (field 6) > get_lifetime_stats_request (field 3), empty.
    assert transport.sent[0].SerializeToString().hex() == READ_PREFIX + "32021a00"
    assert stats == WallConnectorLifetimeStats(1_000_000, 4, 120, 2, 300, 1, 22.5, 310, 500_000, 2_500_000.0)
    assert stats.to_dict()["charging_energy_wh"] == 2_500_000.0
    assert (await client.get_wall_connector_lifetime_stats(WC_DIN)).charging_energy_wh is None


async def test_wall_connector_needs_a_connection_that_routes() -> None:
    client = TedapiClient(FakeTransport())  # the signed connection reaches only the gateway
    with pytest.raises(NotRoutableError):
        await client.get_wall_connector_vitals(WC_DIN)
    with pytest.raises(NotRoutableError):
        await client.get_wall_connector_lifetime_stats(WC_DIN)
    assert DIN != WC_DIN
