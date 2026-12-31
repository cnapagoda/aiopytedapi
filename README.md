# aiopytedapi

An async Python client for the Tesla Powerwall gateway's local TEDAPI.

- **Async only**, built on [aiohttp](https://docs.aiohttp.org/). You pass in the `ClientSession`, so it fits Home Assistant and other asyncio apps.
- **Typed** (`py.typed`, checked with `mypy --strict`).
- **Local**: talks to the gateway on your network. Only the optional `aiopytedapi.cloud` package talks to Tesla's servers.
- **Failures are exceptions**: every one derives from `TedapiError`. `None` only means the gateway doesn't report that value.
- **pypowerwall's interface, async**: the `Powerwall` class has pypowerwall's `Powerwall` methods (ported from pypowerwall 0.25.0), so an asyncio app doesn't need pypowerwall.

> **Status: alpha (0.x).** The API may change between minor versions. Pin `aiopytedapi>=0.3,<0.4`.

## Connections

| Connection | Endpoint | Authenticates with | Can change settings |
|---|---|---|---|
| **Signed** | `/tedapi/v1r` on the gateway's home-network address or its Wi-Fi address (192.168.91.1) | An RSA key registered with the gateway | Yes |
| **Gateway Wi-Fi** | `/tedapi/v1` on 192.168.91.1 | The Wi-Fi password printed on the gateway | No (read-only) |

Registering a key needs Tesla's cloud once: see [Tesla cloud](#tesla-cloud).

## Features

| Feature | Methods | Signed | Gateway Wi-Fi |
|---|---|---|---|
| Network status (Wi-Fi, Ethernet, cellular) | `get_network_status()` | ✅ Powerwall 3 | ✅ Powerwall 3 and 2 |
| Internet check | `get_internet_status()` | ✅ | ✅ |
| Wi-Fi networks in range | `scan_wifi_networks()` | untested | untested |
| Cellular modem info | `get_cellular_modem_info()` | firmware dependent | firmware dependent |
| Firmware update check (never downloads) | `request_update_check()` | untested | untested |
| Wall Connector readings | `get_wall_connector_vitals()`, `get_wall_connector_lifetime_stats()` | — | untested |
| Site import/export limits | `get_site_limits()`, `set_import_limit()`, `set_export_limit()` | ✅ read and write | ✅ read |
| Battery calibration delay | `get_battery_calibration_delay_status()`, `delay_battery_calibration()` | ✅ | — |
| Controllable device programs (Backup Switch, smart breakers) | `get_device_programs()` | untested | — |
| Registered keys | `get_authorized_clients()`, `add_authorized_client()`, `remove_authorized_client()` | ✅ list, add, remove | ✅ list |
| Remote Service Access | `get_remote_service_access()`, `open_remote_service_access()`, `close_remote_service_access()` | ✅ read, open, close | ✅ read |
| Gateway configuration | `get_config()` | ✅ | ✅ |
| Battery inventory (Powerwalls, expansion packs) | `get_battery_inventory()`, `BatteryInventory.from_payloads()` | ✅ | ✅ |

What has been seen on hardware so far:

- **Network status:** Powerwall 3 (firmware 26.34.3) on both connections; Powerwall 2 (26.42.0) on Gateway Wi-Fi only. Over the signed connection a Powerwall 2 answers `MessageFaultError` (`MESSAGEFAULT_ERROR_TIMEOUT`).
- **Internet check:** answered on a Powerwall 3 (26.34.3) on both connections.
- **Cellular modem info:** a Powerwall 3 on 26.34.3 answers `NotSupportedError`.
- **Wi-Fi scan, update check, Wall Connector readings:** built from Tesla's published message schema and not tried on hardware. The Wall Connector requests are routed through the gateway by the Wall Connector's DIN, which is an assumption.
- **Registered keys:** listing, adding and removing on a Powerwall 3 (26.34.3).
- **Site limits:** reading on a Powerwall 3 (26.34.3). Writing has not been tried on hardware.
- **Battery inventory:** built from config.json plus the component readings you pass in (keyed by each Powerwall's DIN); this library doesn't read components itself yet. Tested against recorded payload shapes only.
- **Device programs:** a Powerwall 3 (firmware 26.42.2) with no controllable devices answers the request with empty lists. A program's contents have not been seen on hardware (built from Tesla's published message schema).
- **Calibration delay:** a Powerwall 3 on 26.34.3 and on 26.42.2 answers `NotSupportedError` (the firmware doesn't implement it). The delay command has not been sent to hardware.

## The Powerwall class

`Powerwall` is the high-level client: pypowerwall's `Powerwall` methods, awaited, with the same arguments and results.

```python
import asyncio
from pathlib import Path

import aiohttp

from aiopytedapi import Powerwall, RsaKey


async def main() -> None:
    key = RsaKey.from_pem(Path("tedapi_rsa_private.pem").read_bytes())
    async with aiohttp.ClientSession() as session:
        pw = Powerwall(
            session,
            "192.168.1.50",
            key=key,
            gw_pwd="WIFI_PASSWORD",  # optional: follower Powerwall 3s over the Wi-Fi
            wifi_host="192.168.91.1",  # the gateway's own Wi-Fi address
            wifi_v1r_fallback=True,  # fail over to it when the home network drops
        )
        print(await pw.power())  # {"site": ..., "solar": ..., "battery": ..., "load": ...}
        print(await pw.level(scale=True), await pw.grid_status())
        print(await pw.poll("/api/meters/aggregates"))
        await pw.set_reserve(20)


asyncio.run(main())
```

| | Methods |
|---|---|
| At a glance | `snapshot()` (typed), `capabilities()`, `diagnostics()` (masked) |
| Classic local API | `poll(path)`: `/api/meters/aggregates`, `/api/status`, `/api/system_status`, `/api/system_status/soe`, `/api/system_status/grid_status`, `/api/operation`, `/api/site_info`, `/api/site_info/site_name`, `/vitals`, and pypowerwall's placeholders for the rest |
| Readings | `power()`, `level()`, `grid_status()`, `vitals()`, `status()`, `system_status()`, `alerts()`, `get_time_remaining()`, `version()`, `din()`, `uptime()`, `get_pw3_vitals()` |
| Settings | `get_reserve()`, `set_reserve()`, `get_mode()`, `set_mode()`, `set_operation()`, `get_grid_charging()`, `set_grid_charging()`, `get_grid_export()`, `set_grid_export()`, `get_tou_strategy()`, `set_tou_strategy()`, `get_solar_curtailment()`, `set_solar_curtailment()`, `capture_settings()`, `restore_settings()`, `settings_override()`, `get_config()`, `write_config()` |
| Commands (signed) | `schedule_max_backup()`, `cancel_max_backup()`, `get_backup_events()`, `go_off_grid(confirm=True)`, `request_black_start(confirm=True)`, `reconnect_grid()`, `dispatch_battery_power()`, `resume_battery_operation()`, `remote_service_access()`, `open_remote_service_access()`, `close_remote_service_access()` |
| State | `tedapi_mode` (`"v1r"` or `"full"`), `lan_failed` |

- **Connections**: with `key`, the signed connection (`tedapi_mode == "v1r"`), logged in with `password` or the last 5 characters of `gw_pwd`. With only `gw_pwd`, the Gateway Wi-Fi (`"full"`), read-only.
- **Signed connection without the customer login**: `Powerwall(session, host, key=key, din="...", customer_login=False)` never logs in, on the home network or on the Wi-Fi failover address. `gw_pwd` may still be given: it then only reads follower Powerwall 3s over the Gateway Wi-Fi. Reads, settings and commands work as with the login. The classic API is off, so `get_native_status()` and `get_native_meters_aggregates()` return None, and `energy_exported` / `energy_imported` in `/api/meters/aggregates` are None (not known) instead of 0. `connect()` returns the given DIN without a request. A gateway that answers 401/403 raises `CustomerLoginRequiredError` (a `GatewayAuthError`): connect with the customer password instead.
- **Caching**: answers are reused for `cache_seconds` (default 5), and concurrent reads share one request. Pass `force=True` to read again. After the gateway answers 429 or 503, reads pause for 5 minutes and serve the last answers.
- **Failover**: with `wifi_v1r_fallback`, 3 failed requests in a row on the home network move the signed connection to `wifi_host`. The home network is retried after 8 minutes, then at doubling intervals up to about 2 hours.
- **Commands first**: the signed connection sends requests to the gateway one at a time, and a waiting command takes the next turn ahead of queued reads. The request already with the gateway is not interrupted.
- **Powerwall 3 sites**: every Powerwall's vitals are read: the leader through the gateway, followers over the Gateway Wi-Fi (which needs `gw_pwd` and `wifi_host` on the signed connection, and backs off after a failure).
- **Lifetime energy counters**: read from the gateway's classic `/api/meters/aggregates` with the customer login, when the firmware still serves it.
- **Differences from pypowerwall**: failures raise instead of returning `None`, `go_off_grid()` without `confirm=True` raises `ValueError`, and there is no cloud fallback inside `Powerwall` (use `aiopytedapi.cloud`).

### Override settings for a while

`settings_override()` captures the settings, applies your changes, and puts the captured values back when the block ends, also after an exception or cancellation (signed connection). Build the changes with the functions of `aiopytedapi.config_updates`. Tried on a Powerwall 3 (firmware 26.42.2) with a reserve override.

```python
from aiopytedapi import config_updates as cu

updates = {**cu.grid_export_updates("never"), **cu.mode_updates("backup")}
async with pw.settings_override(updates) as capture:
    save(capture.to_dict())  # your own storage: nothing is restored if the process dies in the block
    ...
```

`capture_settings()` returns a `SettingsCapture` of the raw config values (reserve, mode, grid charging, grid export, time-of-use strategy, solar curtailment); `restore_settings(SettingsCapture.from_dict(saved))` writes it back after a restart. A setting that was absent can't be removed again: an on/off flag (grid charging, solar curtailment) is set to off instead, and any other is left as it is.

### Preview and verify a settings write

`preview_config()` reads the gateway's `config.json` and reports what a write would change, without writing (both connections). `apply_config()` writes (signed connection) and reports before and after: it sends no write when nothing would change, and reads the config back to check the gateway kept the values. `write_config()` and the setters work as before. Tried on a Powerwall 3 (firmware 26.42.2): the reserve, the time-of-use strategy and solar curtailment were written, read back and put back.

```python
updates = {"site_info.backup_reserve_percent": 30}
plan = await pw.preview_config(updates)
print([(v.path, v.before, v.requested) for v in plan.changed])

result = await pw.apply_config(updates)  # verify=True, skip_unchanged=True
print(result.written, result.confirmed, result.unconfirmed)  # unconfirmed: paths the gateway did not keep
```

A requested `False` counts as kept when the gateway drops the flag instead of storing false (a Powerwall 3 on 26.42.2 removes `on_grid_solar_curtailment_enabled` when it is set to false).

The functions `Powerwall` builds its answers with take the gateway data as arguments and do no I/O: `local_api`, `readings`, `vitals`, `meters` and `config_updates`.

### For applications: snapshot, capabilities, diagnostics

An application that isn't moving over from pypowerwall doesn't need the classic API shapes:

```python
from aiopytedapi import Feature, GridState

site = await powerwall.snapshot()  # one typed reading
print(site.grid_power, site.battery_level_app, site.grid_state is GridState.ON_GRID)

caps = await powerwall.capabilities()  # what this connection can do
if caps.supports(Feature.BATTERY_DISPATCH):
    ...

report = await powerwall.diagnostics()  # for a support request, identifiers masked
```

- **`SiteSnapshot`**: power in W (`grid_power` positive importing, negative exporting; `battery_power` positive discharging, negative charging; `solar_power`; `home_power`), `battery_level` and `battery_level_app` in %, `energy_remaining` and `energy_capacity` in Wh, `hours_remaining`, `grid_state`, `reserve`, `mode`, `grid_charging`, `grid_export`, `alerts`, `firmware`, and the lifetime counters in `energy` (Wh) when the gateway serves them. A value the gateway didn't report is `None`, never 0. `snapshot(alerts=False)` skips the vitals, a lighter read. `to_dict()` gives JSON-ready values.
- **`Capabilities`**: the connection (`"signed"` or `"gateway_wifi"`), `can_control`, `powerwall3`, `battery_count` and a set of `Feature`s. It reflects the connection and the hardware; a firmware can still refuse a listed feature with `NotSupportedError`. Nothing is sent to the gateway to try a feature.
- **`diagnostics()`**: the snapshot, capabilities, firmware, config.json and status, with serial numbers, DINs, the site name, passwords and network identifiers replaced by numbered placeholders, so a dump still shows which device is which. `aiopytedapi.diagnostics.redact()` does the same for any gateway data. Masking goes by key names and the shape of Tesla's identifiers: read a dump before you publish it.

### Change events

Applications that poll the gateway can have the library work out what changed. Event types: `grid_state_changed`, `alert_raised`, `alert_cleared`, `firmware_changed`, `mode_changed`, `reserve_changed`, `grid_charging_changed`, `grid_export_changed`, `connection_path_changed` (home network or Wi-Fi failover), `gateway_unreachable` and `gateway_reachable`. A value that is unknown on either side (a failed or partial read, alerts that weren't read) never makes an event. Tried on a Powerwall 3 (firmware 26.42.2) with a reserve change there and back; the other event types are covered by tests only.

```python
from aiopytedapi import compare_snapshots

# In your own polling loop: pure, no I/O.
new = await powerwall.snapshot()
for event in compare_snapshots(previous, new):
    print(event.type.value, event.before, event.after)
previous = new

# Or let the library poll (every 10 s by default, at least cache_seconds).
stream = powerwall.watch().events()
try:
    async for event in stream:
        print(event.to_dict())
finally:
    await stream.aclose()  # removes the watcher's listener and stops polling
```

`powerwall.watch()` returns a `SiteWatcher` that also takes listeners (`add_listener()`, sync or async) and runs as a task (`await watcher.run()`). The first poll only sets the baseline; `gateway_unreachable` follows 3 failed polls in a row (`unreachable_after`).

## TedapiClient

```python
import asyncio
from pathlib import Path

import aiohttp

from aiopytedapi import RsaKey, TedapiClient


async def main() -> None:
    key = RsaKey.from_pem(Path("tedapi_rsa_private.pem").read_bytes())
    async with aiohttp.ClientSession() as session:
        client = TedapiClient.signed(session, "192.168.1.50", key, password="ABCDE")
        await client.connect()

        status = await client.get_network_status()
        print(status.active, status.to_dict())

        limits = await client.get_site_limits()
        print(limits.import_limit_kw, limits.export_limit_kw)

        for c in (await client.get_authorized_clients()).clients:
            print(c.fingerprint[:16], c.type, c.state)


asyncio.run(main())
```

`password` is the customer login password (the last 5 characters of the Gateway Wi-Fi password on most gateways). It's used to fetch the DIN. Pass `din=` instead if you already know it.

For the Gateway Wi-Fi connection:

```python
client = TedapiClient.wifi(session, "WIFI_PASSWORD")
```

## Tesla cloud

`aiopytedapi.cloud` signs in to Tesla, changes energy-site settings through the Owner API, and registers a signed-connection key with your Powerwall. It needs the `cloud` extra (httpx with HTTP/2, which Tesla requires):

```bash
pip install "aiopytedapi[cloud]"
```

```python
from aiopytedapi.cloud import (
    EnergySiteClient,
    OwnerApi,
    build_auth_url,
    exchange_code,
    open_client,
    parse_callback,
    register_key,
)
from aiopytedapi.cloud.token_file import save_token_async


async def save(token):  # called with each refreshed token
    await save_token_async(".pypowerwall.auth", email, token)


client = await open_client()  # built in a worker thread: safe on Home Assistant's event loop
login = build_auth_url()
# The user signs in at login.url and pastes the URL they land on:
token = await exchange_code(client, parse_callback(pasted_url, login.state), login.code_verifier)
api = OwnerApi(client, token, on_token_update=save)  # an async function is awaited
site = EnergySiteClient(api)
await site.set_storm_watch(True)
state = await register_key(api, (await site.connect()).site_id, key)
```

**Fleet API (official).** The Owner API is the Tesla app's own, unofficial API and remains the default. `FleetApi` is a second backend for Tesla's official Fleet API, with the same surface (`request()`, `products()`, `energy_sites()`, token refresh and the same errors) and usable anywhere an `OwnerApi` is: `EnergySiteClient` takes either (both satisfy the `CloudApi` protocol). It needs your own developer application at Tesla (a client ID, and a client secret for the sign-in) and a token with the energy scopes. Registering the application as a partner account (a domain with a public key, once per region) is something you do once on Tesla's side; this library doesn't do it. Reading a site through `FleetApi` (products, site info, live status, tariff, history) was tried against Tesla with an existing token. The sign-in link, the code exchange and the token refresh have not been completed against Tesla: the token host answers a made-up refresh token with the expected refusal, and that is all that was tried.

```python
from aiopytedapi.cloud import (
    FLEET_API_BASE_URLS,
    EnergySiteClient,
    FleetApi,
    build_fleet_auth_url,
    exchange_fleet_code,
    parse_callback,
)

login = build_fleet_auth_url(CLIENT_ID, REDIRECT_URI)  # the user signs in at login.url
code = parse_callback(pasted_url, login.state)
token = await exchange_fleet_code(
    client,
    code,
    client_id=CLIENT_ID,
    client_secret=CLIENT_SECRET,  # used for this call only, never stored or logged
    redirect_uri=REDIRECT_URI,
    audience=FLEET_API_BASE_URLS["eu"],
)
api = FleetApi(client, token, client_id=CLIENT_ID, region="eu", on_token_update=save)  # or base_url=...
site = EnergySiteClient(api)
await site.set_reserve(30)
```

`region` is "na" (the default), "eu" or "cn". Tokens are exchanged and refreshed at `fleet-auth.prd.vn.cloud.tesla.com`, the host Tesla's Fleet API documentation requires; pass `token_url` for another one, such as China's. Registering a key through the Fleet API (`register_key`) is accepted by the types but not tried against Tesla.

**Cloud relay.** Tesla's cloud can carry the signed connection's requests to the gateway (`device_command`, an endpoint Tesla does not document), so a gateway that is not on your network can still be read with a key it has verified:

```python
from aiopytedapi import Powerwall, TedapiClient
from aiopytedapi.cloud import CloudRelayTransport

client = TedapiClient(CloudRelayTransport(api, site_id, key))  # api: an OwnerApi or a FleetApi
config = await client.get_config()
inventory = await client.get_battery_inventory()

pw = Powerwall.from_transport(CloudRelayTransport(api, site_id, key), din=din)  # the facade, read-only
power = await pw.power()
alerts = await pw.alerts()
```

It only reads unless you pass `allow_commands=True`, never sends a request twice and can't address follower Powerwalls. Read on a Powerwall 3 (firmware 26.42.2) through the Fleet API and the Owner API (config.json, status, components, system info, backup events, network status, authorized clients, battery inventory, site limits; an answer took about a second). With `allow_commands=True`, a config.json write (the backup reserve) and a cancel max backup command reached the gateway through the Fleet API; dispatch, max backup and off-grid commands have not been tried through it. A gateway that Tesla can't reach raises `GatewayConnectionError`. On the Fleet API, each request may be charged to your developer application; `Powerwall` does not use the relay.

**History.** The gateway keeps no history, so energy, backup and charge history come from Tesla's cloud (read-only, cached for 5 minutes; times must be timezone-aware, and the zone defaults to the site's own). Read on one site (a Powerwall 3, no Wall Connector, no time-of-use plan) through the Owner API and the Fleet API:

```python
day = await site.get_history("energy", "day")  # kinds: HISTORY_KINDS, periods: HISTORY_PERIODS
print(day.total("solar_energy_exported"), len(day.series))
month = await site.get_history("backup", "month")  # outages and backup events
sessions = await site.get_charge_sessions(start, end)  # Wall Connector charge sessions
```

`history.energy_totals()` sums an `energy` history into kWh totals (grid, battery, solar and home energy, and the flows between them), `history.day` is the local day its first entry is for, and `max_age=` on both reads asks for an answer no older than that many seconds instead of the 5-minute cache.

What Tesla answered there: `energy`, `power`, `soe` and `self_consumption` give a `time_series` list; `backup` gives an `events` list (a `timestamp` and a `duration` each), which is its `series`; `time_of_use_energy` gives an empty answer (an empty `series`); `time_of_use_self_consumption` gives HTTP 404 (`CloudError`); and the charge sessions of a site without a Wall Connector are an empty `series`, so the shape of a session has not been seen.

Unless Tesla verifies the key at once (`register_key` returns 3), approve it within about 10 minutes: switch a Powerwall 3's On/Off switch off and back on. `wait_for_key_state()` asks Tesla until the key is verified, times out or is removed. `aiopytedapi.cloud.token_file` reads and writes pypowerwall's `.pypowerwall.auth` and `.pypowerwall.site` files. Its functions have `*_async` twins (`load_token_async()`, `save_token_async()`, `remove_token_async()`, `read_site_file_async()`, `write_site_file_async()`) that do the file work in a worker thread. `on_token_update` may be a plain or an async function; it runs on the event loop, so save the token from an async one that awaits `save_token_async()`.

## Command line

Installing the package adds an `aiopytedapi` command (also `python -m aiopytedapi`) for scripts and for tools that aren't written in Python. It only reads: no command changes a setting. Answers are JSON.

### Which set-up works: doctor

`doctor` tries each piece of a set-up once, one after another and read-only (the customer login, the DIN, one config.json read for each connection, one classic API read), and says which set-up works and what to pass to `Powerwall(...)`. It exits 0 when at least one way to read the gateway works, else 1. Tried on a Powerwall 3 (firmware 26.42.2) on the home network, on the gateway's own Wi-Fi, and with both (the Gateway Wi-Fi and failover checks included).

```bash
export AIOPYTEDAPI_GW_PWD=...
aiopytedapi --host 192.168.1.50 --key tedapi_rsa_private.pem --wifi-host 192.168.91.1 doctor
```

```json
{
  "checks": [
    {"detail": "the gateway answers over HTTPS (HTTP 200)", "error": "", "name": "reachable", "status": "ok"},
    {"detail": "the gateway accepts the customer login with the last 5 characters of the gateway Wi-Fi password", "error": "", "name": "customer_login", "status": "ok"},
    {"detail": "this gateway insists on the customer login: the key alone is refused", "error": "CustomerLoginRequiredError", "name": "signed_without_login", "status": "failed"}
  ],
  "ok": true,
  "powerwall_options": {"customer_login": true, "gw_pwd": true, "host": "192.168.1.50", "key": true},
  "recommendation": "Use the signed connection with the customer login: Powerwall(session, host, key=key, password=...)."
}
```

(The example shows three of the eight checks.) `powerwall_options` shows secrets and the DIN as `true`, meaning "pass yours". The answer holds no secret and leaves out the DIN unless `--show-din` is given. In Python: `await aiopytedapi.diagnose(session, host, key=key, gw_pwd=...)` returns a `DoctorReport`.

`--din` gives the gateway's DIN. With `--key` and no customer password, the other commands then use the signed connection without the customer login (`Powerwall(..., din=..., customer_login=False)`).

```bash
aiopytedapi scan 192.168.1.0/24
export AIOPYTEDAPI_GW_PWD=...                 # the gateway Wi-Fi password
aiopytedapi snapshot                          # Gateway Wi-Fi, 192.168.91.1
aiopytedapi --host 192.168.1.50 --key tedapi_rsa_private.pem snapshot --no-alerts
aiopytedapi capabilities
aiopytedapi diagnostics > powerwall-diagnostics.json
```

`--key` uses the signed connection, with the customer password from `--password` or `AIOPYTEDAPI_PASSWORD` (else the last 5 characters of the Wi-Fi password). Prefer the environment variables to `--gw-pwd` and `--password`: other users of the machine can see command-line arguments. The exit status is 1 when the gateway can't be read.

## Record and replay

For a site whose hardware can't be tried here (a Powerwall 2, a Gateway 1, a Backup Switch), one command writes the gateway's answers to a file with identifying values masked, and the file can be sent in. The library, and applications built on it, then run against that file as if it were the gateway, in tests and from the command line.

```bash
aiopytedapi --key tedapi_rsa_private.pem record powerwall-recording.json   # read-only requests; --force overwrites, --unmasked keeps identifiers
aiopytedapi --replay powerwall-recording.json snapshot                     # also capabilities and diagnostics
```

```python
async with powerwall.record() as recording:  # the block's reads go to the gateway
    await powerwall.snapshot()
await recording.masked_copy().save_async("recording.json")
replayed = Powerwall.replay(await Recording.load_async("recording.json"))  # no session, no network
```

A replay answers each request with its recorded answers in order and repeats the last one, so polling a short recording keeps working; a request with no recorded answer raises `ReplayMissError`. A replayed write replays its recorded answer and changes nothing. `RecordingTransport` and `ReplayTransport` (and `RecordingNativeApi` / `ReplayNativeApi` for the classic API) work with `TedapiClient` directly. Not tried on hardware.

**Read the file before publishing it.** Masking works from key names and from the shape of Tesla's identifiers, so a value the gateway reports under a name the masker doesn't know is not masked. A number under an identifying name (the gateway's IP address) is written as 0. A DIN keeps its part number (`1707000-11-J--**REDACTED-1**`): it names the product, and the Powerwall 3 readings are built from it. The site's country, state, electricity distributor, time zone and commissioning date are not masked. A recording made with `--unmasked` (or not passed through `masked_copy()`) holds the site's DINs, serial numbers, site name, network names and keys: keep it to yourself.

## Finding the gateway

```python
from aiopytedapi.scan import scan

for gateway in await scan(session, "192.168.1.0/24"):
    print(gateway.ip, gateway.din, gateway.firmware)
```

## Safety

Some commands change how your Powerwall and your site behave.

- **Site limits:** an installer may have set the import or export limit to meet your grid connection agreement (for example a network export limit). Don't raise or remove one unless you're allowed to.
- **Calibration delay:** the gateway allows a limited number of delays, and each may use one.
- **Off-grid** (`go_off_grid()`) opens the grid contactor: the home runs on battery and solar alone, and loses power if the battery runs out before `reconnect_grid()`. Check the grid status after each. `request_black_start()` asks the gateway to start that transition now, for a gateway that accepts `go_off_grid()` and stays on the grid; it has not been tested on hardware.
- **Battery dispatch** (`dispatch_battery_power()`) overrides the backup reserve and export settings while it runs and may affect your warranty. Use short durations. A charge dispatch does not override the grid charging setting: on a Powerwall 3 (firmware 26.42.2) with grid charging off, a charge dispatch (and max backup) charged from solar only and left the house on the grid; with grid charging on, the same dispatch drew the rest from the grid.
- **Remote Service Access** (`open_remote_service_access()`) lets Tesla's cloud relay signed commands to the gateway, and Tesla's support reach it, until the window closes; on firmware 27.2.0 battery dispatch works only that way. Keep the window short (30 minutes by default), and leave a window opened in the Tesla app alone: opening one sets it to end `duration_seconds` from now, which may be sooner, and closing ends it.
- **Removing a key** stops that client sending commands. Removing the key you sign with is refused unless you pass `allow_current_key=True`.

Every command that changes something is logged: routine ones (settings, site limits, dispatch, max backup, calibration delay) at INFO; going off-grid, reconnecting, a black start, key changes and Remote Service Access at WARNING. You use these commands at your own risk; check your warranty and your grid connection agreement first.

## Privacy

Models keep values that identify a home or a person (Wi-Fi SSID, MAC and IP addresses, key descriptions, DINs and serial numbers) out of `repr`, and `to_dict()` only includes them with `details=True`. The gateway's Wi-Fi password is never parsed. `get_config()` returns the gateway's full configuration, which includes identifiers: don't log or publish it.

## Projects using aiopytedapi

- [Tesla Powerwall TEDAPI](https://github.com/cnapagoda/ha-powerwall-tedapi): a Home Assistant integration for local monitoring and control of a Powerwall 3, Powerwall 2 or Powerwall+. It uses this library for every read and command.
- [aiopytedapi-proxy](https://github.com/cnapagoda/aiopytedapi-proxy): an HTTP proxy for the gateway with the pypowerwall proxy's API.

Using it in your own project? Open an issue or a pull request to add it here.

## Credits

The wire schema, the request formats, the classic API mapping, the failover and the `Powerwall` interface come from [pypowerwall](https://github.com/jasonacox/pypowerwall) (MIT, Jason A. Cox), which in turn credits Matthew1471's Tesla-API, Nexarian's TEDAPI work and [Teslemetry/tesla-protocol](https://github.com/Teslemetry/tesla-protocol). The Owner API handling in `aiopytedapi.cloud` follows [TeslaPy](https://github.com/tdorssers/TeslaPy) (MIT, Tim Dorssers) as pypowerwall vendors it. See [NOTICE](NOTICE).

This project is not affiliated with or endorsed by Tesla.

## Development

```bash
pip install -e ".[cloud]" pytest pytest-asyncio pytest-cov mypy ruff types-protobuf
ruff check . && mypy && pytest --cov
```

The protobuf bindings are generated: change `src/aiopytedapi/_proto/tedapi.proto`, then run `bash tools/gen_proto.sh`. Never edit `tedapi_pb2.py` by hand.

## Licence

MIT. See [LICENSE](LICENSE).
