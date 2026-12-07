"""Placeholder answers for the /api/* endpoints TEDAPI has no data for
(aiopytedapi.local_api_stubs), as pypowerwall v0.25.0 (MIT, Jason A. Cox)
gives them."""

from __future__ import annotations

import json

import pytest

from aiopytedapi import local_api_stubs as stubs


class TestStubEndpoints:
    def test_sitemaster(self) -> None:
        sitemaster = stubs.stub_endpoint("/api/sitemaster")
        assert sitemaster["status"] == "StatusUp"
        assert sitemaster["running"] is True

    @pytest.mark.parametrize("path", ["/api/meters/readings", "/api/networks", "/api/site_info/grid_codes"])
    def test_timeouts(self, path: str) -> None:
        assert stubs.stub_endpoint(path) == stubs.TIMEOUT == "TIMEOUT!"

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("/api/devices/vitals", None),
            ("/api/meters/solar", None),
            ("/api/solar_powerwall", {}),
            ("/api/system_status/grid_faults", []),
            ("/api/tesla/tariff_rate", {}),
            ("/api/troubleshooting/problems", {"problems": []}),
            ("/api/customer", {"registered": True}),
            ("/api/auth/toggle/supported", {"toggle_auth_supported": True}),
        ],
    )
    def test_small(self, path: str, expected: object) -> None:
        assert stubs.stub_endpoint(path) == expected

    def test_powerwalls_shape(self) -> None:
        powerwalls = stubs.stub_endpoint("/api/powerwalls")
        assert powerwalls["enumerating"] is False
        assert powerwalls["powerwalls"][0]["PackagePartNumber"] == "2012170-25-E"
        assert "commissioning_diagnostic" in powerwalls["powerwalls"][0]

    def test_meters(self) -> None:
        assert isinstance(stubs.stub_endpoint("/api/meters"), list)
        assert isinstance(stubs.stub_endpoint("/api/meters/site"), list)
        assert isinstance(stubs.stub_endpoint("/api/solars/brands"), list)

    def test_every_stub_is_json(self) -> None:
        for path in stubs.STUB_ENDPOINTS:
            json.dumps(stubs.stub_endpoint(path))
        assert "/api/meters/aggregates" not in stubs.STUB_ENDPOINTS

    def test_answers_are_copies(self) -> None:
        first = stubs.stub_endpoint("/api/powerwalls")
        first["powerwalls"].clear()
        assert stubs.stub_endpoint("/api/powerwalls")["powerwalls"]

    def test_unknown(self) -> None:
        assert stubs.stub_endpoint("/api/nope") == {"ERROR": "Unknown API: /api/nope"}
