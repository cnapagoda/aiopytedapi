# Changelog

## Unreleased

- Request Powerwall 2 `POD_MinCellTemp` and `POD_MaxCellTemp` in the existing device controller query and expose each reading in the matched `TEPOD` vitals block when reported.

## 0.4.0 (2026-12-12)

- **Fleet API backend** (`aiopytedapi.cloud`): `FleetApi` talks to Tesla's official Fleet API (region base URLs `FLEET_API_BASE_URLS`, token requests at `FLEET_AUTH_TOKEN_URL`, the `fleet-auth` host Tesla's documentation requires, with your application's `client_id`) with the same surface and errors as `OwnerApi`, and no app-impersonation headers. `build_fleet_auth_url()` / `exchange_fleet_code()` (the client secret is used for that one call only) / `refresh_fleet_token()` sign in and refresh. You need your own registered developer application. Site reads through `FleetApi` were tried against Tesla with an existing token; the sign-in, the code exchange and the refresh were not completed against Tesla.
- New `CloudApi` protocol (`request()`, `products()`): `EnergySiteClient` and the key registration functions accept any backend. `OwnerApi` is unchanged in behaviour (it now shares its token refresh, 401 retry and error mapping with `FleetApi`); `EnergySite` and `TokenCallback` also live in `aiopytedapi.cloud.api` and are still importable from `owner_api`. Registering a key through the Fleet API is not tried against Tesla.
- **Cloud history** (`aiopytedapi.cloud`): `EnergySiteClient.get_history(kind, period, start=, end=, time_zone=)` reads `calendar_history` (energy, backup, power, state of energy, self-consumption and time-of-use kinds; `HISTORY_KINDS`, `HISTORY_PERIODS`) and `get_charge_sessions(start, end)` reads Wall Connector charge sessions (`telemetry_history?kind=charge`). Both return a `SiteHistory` (`series`, `raw`, `total(key)`, `to_dict()`), need timezone-aware datetimes, use the site's time zone unless one is given, and are cached for 300 s (32 entries). Read-only. Tried against Tesla on one site through both APIs: the `backup` kind's `series` is Tesla's `events` list, and an empty answer (a time-of-use kind on a site without such a plan) or a null list (charge sessions without a Wall Connector) is an empty `series`.
- **Change events** (`aiopytedapi.events`): `compare_snapshots(before, after)` is a pure function that lists what changed between two `SiteSnapshot`s as `SiteEvent`s (`EventType`: grid state, alert raised/cleared, firmware, mode, reserve, grid charging, grid export, connection path, gateway unreachable/reachable), in a fixed order. A value that is unknown on either side (None, unknown grid state, empty firmware, alerts not read) never makes an event; the reserve needs a change of 0.05 % or more.
- **`SiteWatcher`** / `Powerwall.watch(interval=, alerts=)`: polls the snapshot, delivers events to sync or async listeners (`add_listener()` returns a remove function; a failing listener is logged by event type and doesn't stop the others), `run()` and the `events()` async generator. The first poll sets the baseline; `gateway_unreachable` after `unreachable_after` failed polls in a row and `gateway_reachable` once it reads again, followed by the changes during the outage. Not tried on hardware.
- **Doctor** (`aiopytedapi.doctor`): `diagnose(session, host, key=, gw_pwd=, password=, wifi_host=, din=)` tries each connection set-up once, one after another and read-only (reachability, the customer login, the signed connection with and without the login, the Gateway Wi-Fi, the signed connection on the Wi-Fi address, the classic API, the firmware) and returns a `DoctorReport` of `Check`s (`CheckStatus` ok / failed / skipped), a plain recommendation and the `Powerwall(...)` options that would work (secrets and the DIN as `True`). A gateway problem is a failed check, never an exception. Not tried on hardware.
- **Command line**: `aiopytedapi doctor [--show-din]` prints the report as JSON (exit status 0 when a way to read the gateway works, else 1; not with `--replay`). New global `--din`: with `--key` and no customer password, the commands build the `Powerwall` with `din=` and `customer_login=False`; without `--din` nothing changes.
- **Record and replay** (`aiopytedapi.recording`): `Powerwall.record()` is an async context manager that records the gateway's answers (the main and follower transports and the classic API) in a `Recording`; `Recording.masked_copy()` replaces identifying values consistently across the whole recording (DINs also in routing values and dictionary keys, serial numbers, the site name, network names, public keys; JSON inside envelopes is masked as JSON); `save()` / `load()` and `save_async()` / `load_async()` write and read it as JSON, with envelopes as readable protobuf-JSON. `Powerwall.replay(recording)` answers from it with no session and no network. `RecordingTransport`, `ReplayTransport`, `RecordingNativeApi` and `ReplayNativeApi` work with `TedapiClient` directly; a request with no recorded answer raises the new `ReplayMissError`. Read a recording before publishing it: masking works from key names and the shape of Tesla's identifiers. Not tried on hardware.
- **Command line**: `aiopytedapi record FILE` reads what a report needs (read-only requests) and writes a masked recording (`--unmasked`, `--force`); `--replay FILE` runs `snapshot`, `capabilities` and `diagnostics` against a recording.
- Tried on a Powerwall 3 (firmware 26.42.2): the doctor, a masked recording and its replay, the device programs request (empty lists on a site without controllable devices), `preview_config()` / `apply_config()`, `settings_override()`, `set_tou_strategy()`, `set_solar_curtailment()` (the gateway removes the flag when it is set to false) and `capture_settings()` / `restore_settings()`, and the change watcher with a reserve change. Also seen there: a charge dispatch and max backup charge from solar only while grid charging is off, and from the grid once it is on.
- `aiopytedapi.diagnostics.Redactor` masks several documents with one set of placeholders (`redact()` uses it, unchanged). With `keep_part_numbers=True` a DIN keeps its part number and its form (`1234567-00-A--**REDACTED-1**`); masked recordings use it, so a replayed Powerwall 3 site still builds its vitals from the masked DINs (with fully masked DINs they came back empty).
- Masking (`redact()`, `Powerwall.diagnostics()`, recordings) also covers values named `company` and `phone` (the installer's details in config.json). The country, state, distributor, time zone and commissioning date stay readable.
- `SignedTransport.sign_in()` makes the customer login now and returns its session token; `NativeApi.adopt_token()` uses it for the classic API. The doctor shares its one login this way.
- **Controllable device programs**: `TedapiClient.get_device_programs()` / `Powerwall.get_device_programs()` read the load programs of the gateway's controllable devices (Backup Switch, smart breakers), active and inactive, optionally limited to some device ids. Read-only; signed connection only. Not tried on hardware.
- **Time-of-use strategy and solar curtailment**: `Powerwall.get_tou_strategy()` / `set_tou_strategy()` (`strategy.TOU_mode`) and `get_solar_curtailment()` / `set_solar_curtailment()` (`site_info.on_grid_solar_curtailment_enabled`, absent means off). The setters go through `apply_config()` and return a `ConfigChange`; signed connection only. The gateway is reported to store any strategy string without checking it. Not tried on hardware.
- **Capture and restore settings**: `Powerwall.capture_settings()` returns a `SettingsCapture` (raw config values of the reserve, mode, grid charging, grid export, strategy and curtailment; `to_dict()` / `from_dict()` for saving), `restore_settings()` writes it back (a key that was absent can't be removed: an on/off flag is set to False instead, any other is left alone), and `settings_override()` is an async context manager that applies changes and restores the captured values on exit, also after an exception or cancellation. Not tried on hardware.

- **Preview and verify config writes**: `Powerwall.preview_config()` / `TedapiClient.preview_config_update()` show what a config.json write would change without writing; `apply_config()` / `apply_config_update()` write and return a `ConfigChange` (before, requested and read-back values per path, `confirmed`/`unconfirmed`), skip the write when nothing changes and read the config back by default. If the read-back fails the result still says the write went through (`verified` False). Existing setters and `write_config()` are unchanged. Not tried on hardware.

## 0.3.2 (2026-12-09)

- **Signed connection without the customer login** on `Powerwall`: `Powerwall(session, host, key=key, din="...", customer_login=False)`. Nothing logs in, on the home network or on the Wi-Fi failover address, and the last 5 characters of `gw_pwd` are not used as the customer password: `gw_pwd` then only reads follower Powerwall 3s over the Gateway Wi-Fi. Reads, settings and commands work as with the login. Tested on a Powerwall 3 (firmware 26.34.3) on both addresses: reads and settings writes.
- **Without the login the classic API is off**: `get_native_status()` and `get_native_meters_aggregates()` return None without a request, and `energy_exported` / `energy_imported` in `/api/meters/aggregates` are None (not known) instead of 0. `connect()` returns the given DIN without a request.
- **`CustomerLoginRequiredError`** (a `GatewayAuthError`): raised when the gateway answers 401/403 to a signed connection that has no customer login, on `Powerwall` and on `TedapiClient.signed()` without a password. `GatewayAuthError` itself still means the gateway refused the password.
- **Failover without the login**: the retry of the home network is a signed read, as the gateway's DIN request needs the login. `FailoverTransport` takes `din=`.
- `Powerwall(..., din="...")` also works with the login: requests then don't look the DIN up first (`connect()` still asks the gateway for it).

## 0.3.1 (2026-12-08)

- **Fewer gateway requests on a forced read**: one `force=True` call on `Powerwall` now fetches each answer it needs once. `power(force=True)` asked for the configuration three times; on a Powerwall 3 a forced power read is 3 requests instead of 5.
- **Classic API after a failure**: `force=True` no longer asks again for a classic API endpoint that just failed; the last good answer is served for the 5 minute wait, as without `force`.
- **Key waiting for confirmation**: a valid signed answer that happens to hold the words "authorization not verified" (in a Wi-Fi name or a key's description) is no longer read as a key waiting for confirmation. Only the gateway's plain-text message counts.
- **Log levels**: routine commands (settings writes, site limits, battery dispatch and resume, max backup, calibration delay) log at INFO instead of WARNING. Going off-grid, reconnecting, a black start, adding or removing a key, and an unexpected answer still log a WARNING.

## 0.3.0 (2026-12-08)

Everything the Powerwall TEDAPI integration used pypowerwall for, ported to asyncio from pypowerwall 0.25.0, so an asyncio app no longer needs pypowerwall.

- **`Powerwall`**: a high-level client with pypowerwall's `Powerwall` methods, awaited: `poll("/api/...")` with the classic local API answers built from TEDAPI data, `power()`, `level()`, `grid_status()`, `vitals()`, `status()`, `system_status()`, `alerts()`, `get_time_remaining()`, `version()`, `din()`; settings (`get_`/`set_reserve`, `_mode`, `_grid_charging`, `_grid_export`, `set_operation()`, `write_config()`); and the commands below. Answers are cached for `cache_seconds`, and concurrent reads share one request. On the Powerwall 2 capture in the tests, its answers match pypowerwall's.
- **Connections as pypowerwall's `tedapi_mode`**: `"v1r"` (signed, the customer password defaulting to the last 5 characters of the Wi-Fi password) and `"full"` (Gateway Wi-Fi, read-only).
- **LAN to Wi-Fi failover** (`FailoverTransport`): after 3 failed requests on the home network the signed connection moves to the gateway's Wi-Fi address and retries the home network after 8 minutes, doubling after each failed retry up to about 2 hours. If the home network is down when the client starts, it starts on the Wi-Fi. A command over the Wi-Fi needs a read there within the last minute.
- **Powerwall 3 vitals for every Powerwall**: the leader through the gateway, followers over the Gateway Wi-Fi (which backs off after a failure).
- **Signed GraphQL queries** (`TedapiClient.query()`, `get_status()`, `get_device_controller()`, `get_components()`) with the extra signals pypowerwall asks for.
- **System info** (`get_system_info()`, `get_firmware_version()`).
- **Commands**: max backup (`schedule_max_backup()`, `cancel_max_backup()`, `get_backup_events()`), off-grid (`go_off_grid()`, `reconnect_grid()`, and `request_black_start()` for a gateway that accepts go off-grid and stays on the grid; not tested on hardware), battery dispatch (`dispatch_battery_power()`, `resume_battery_operation()`), and `update_config()`.
- **Classic API with the customer login** (`NativeApi`): the lifetime energy counters of `/api/meters/aggregates` and the gateway's start time from `/api/status`. A failed endpoint serves its last answer for 5 minutes.
- **Gateway scan** (`aiopytedapi.scan`): find gateways on a network.
- **Builders without I/O** (`local_api`, `readings`, `vitals`, `meters`, `config_updates`), for code that fetches the gateway data itself.
- **Tesla cloud** (`aiopytedapi.cloud`, the `cloud` extra, httpx with HTTP/2): Tesla sign-in, the Owner API energy-site settings (mode, reserve, grid charging and export, storm watch, off-grid reserve, tariff), registering a signed-connection key with the Powerwall, and pypowerwall's token files.
- A routed request on the signed connection now works for the leader's own DIN (a site with several Powerwalls). A follower still needs the Gateway Wi-Fi.
- **Read-only checks**: `get_internet_status()` (the gateway tests its internet connection), `scan_wifi_networks()`, `get_cellular_modem_info()` and `request_update_check()` (never asks for a download). The last three are not tested on hardware.
- **Wall Connector readings**: `get_wall_connector_vitals()` and `get_wall_connector_lifetime_stats()`, routed through the gateway. Not tested on hardware.
- **Friendlier to an event loop that must not block** (Home Assistant): `cloud.open_client()` builds the Tesla client in a worker thread, and the token file helpers have `*_async` twins.
- **A command no longer waits behind queued reads**: requests still go to the gateway one at a time, but a waiting command takes the next turn. The request already with the gateway is not interrupted.
- `connect()` is fetched once when several requests start together, and the failover counts requests that were already waiting during a failure as one failure, not several.
- The signed connection makes each request's RSA signature in a worker thread, so signing no longer holds up the event loop.
- **For applications** (Home Assistant and other energy managers), on `Powerwall`:
  - `snapshot()` returns a typed `SiteSnapshot`: the four power flows with fixed signs, battery level and energy, grid state, settings, alerts, firmware and the lifetime counters. A value the gateway didn't report is `None`, never 0.
  - `capabilities()` returns `Capabilities`: the connection, whether it can control, Powerwall 3 or not, and a set of `Feature`s. It reflects the connection and the hardware, not the firmware.
  - `diagnostics()` returns the site's data with serial numbers, DINs, the site name, the customer id, passwords and network identifiers masked; `aiopytedapi.diagnostics.redact()` masks any gateway data.
- **Command line**: `aiopytedapi` (or `python -m aiopytedapi`) with `scan`, `snapshot`, `capabilities` and `diagnostics`. Read-only, JSON answers.
- `OwnerApi`'s `on_token_update` may be an async function, which is awaited, so a refreshed token can be saved without blocking the event loop.
- New exceptions: `QueryError`, `NotRoutableError`, `NotAvailableError`.

## 0.2.0 (2026-11-23)

- Battery inventory: `BatteryInventory` lists each Powerwall (leader, follower, or behind a separate gateway) and its expansion packs, with DIN, serial and part number, and each unit's slot in its Powerwall's component readings. Built by `TedapiClient.get_battery_inventory()` or `BatteryInventory.from_payloads()`. Configured packs that don't report have no slot; unlisted packs found in the readings are included; phantom rows (no serial, almost no energy) are skipped.

## 0.1.0 (2026-11-19)

First release.

- Async client (`TedapiClient`) over an aiohttp session you provide, with two connections: signed (`/tedapi/v1r`, RSA key) and Gateway Wi-Fi (`/tedapi/v1`, Wi-Fi password, read-only).
- Network status: each interface's state, connectivity and signal strength.
- Site import/export limits: read on both connections, set over the signed connection.
- Battery calibration delay: status and delay, over the signed connection.
- Registered keys: list on both connections; add and remove over the signed connection.
- Gateway configuration (config.json) read.
- Typed exceptions for every failure (`TedapiError` and subclasses).
