# ARCHITECTURE.md — Kulutusvaikutus

Home Assistant custom integration that calculates **kulutusvaikutus** (Finnish electricity-contract effect) in realtime and exposes it as sensors.

> Status: design document. This file, together with `AGENTS.md`, is the complete specification (product + design + build rules). No separate project-spec file exists. Section 11 records decisions confirmed with the maintainer.

## 1. Domain

Product requirement (normative):

- Kulutusvaikutus is a Finnish electricity-contract type: **average spot price − consumption-weighted average spot price** for the same period.
- Billing period is always a full calendar month; values reset on the 1st (Europe/Helsinki).
- Sensors per period (§4): consumption effect + consumption-weighted average price. Periods: current month always; last 7/14/30/60 days configurable (default preselect 30).
- Cheap electricity (§4): boolean driven by current spot vs. tracking-period weighted average; numeric 0–1 linear version.
- Spot prices: user-supplied HA sensor (numeric €/kWh) or fetched from [sahkotin.fi](https://sahkotin.fi/api) — fetch all available data, cache, exponential backoff capped at 15 min, fetch tomorrow after 15:00 EET.
- Config options: spot source, price resolution (1h / 15min), additional periods, tracking period, update interval (1/5/15/30/60 min). Tooling: `uv` + `ty` strict, 100% coverage, CSV validation, GitHub CI with automatic releases (see `AGENTS.md`). Must run efficiently on Raspberry Pis.

Formula used for a period:

```text
kulutusvaikutus = average_spot_price − consumption_weighted_average_price
weighted_avg    = Σ(price_i × kWh_i) / Σ(kWh_i)
average         = mean(price_i) over all intervals in the period
```

- Billing period is always a **full calendar month**; values reset on the 1st (Europe/Helsinki).
- Units: €/kWh for both terms and the difference.
- Zero-consumption periods: weighted average is undefined → sensor is `unknown`/unavailable, never divide by zero.
- Sign: bills print kulutusvaikutus as a negative credit line (e.g. −2.16 c/kWh); sensors report the positive saving (0.0216 €/kWh) per the definition above.

## 2. System overview

```text
┌──────────────────────── Home Assistant ────────────────────────┐
│                                                                │
│  ┌─────────────────┐   ┌──────────────┐   ┌────────────────┐  │
│  │ coordinator.py  │──▶│ calculation  │   │ sensor.py      │  │
│  │ (poll timer)    │   │ .py (pure)   │◀──│ (entities)     │  │
│  └────┬──────┬─────┘   └──────────────┘   └────────────────┘  │
│       │      │                                                 │
│       ▼      ▼                                                 │
│  prices.py   HA registry / recorder                            │
│  (sahkotin  │                                                 │
│   .fi client)│                                                 │
└──────┬───────┴──────────────────────────────────────────────────┘
       │ HTTPS
       ▼
sahkotin.fi/prices  (+ optional user spot/consumption sensors via HA state machine)
```

- **This is a HA integration, not a Supervisor addon** (per maintainer correction). It runs inside HA's process, so no Docker, no MQTT broker, no separate REST server.
- One **config entry** = one contract setup (`async_setup_entry`); its `runtime_data` holds the coordinator + price client.
- All sensors share a single `DataUpdateCoordinator` to avoid N polls and duplicate state writes.

## 3. Components

| File | Responsibility |
|------|----------------|
| `__init__.py` | `async_setup_entry` / `async_unload_entry`; build coordinator, forward platforms |
| `manifest.json` | domain, version, `config_flow` (true once `config_flow.py` exists — hassfest rejects the promise before that), `iot_class` (polling), requirements |
| `config_flow.py` | UI wizard + options flow (see §7) |
| `coordinator.py` | `DataUpdateCoordinator[KulutusvaikutusData]`; schedules next poll, triggers calculation, publishes results |
| `prices.py` | sahkotin.fi client, cache, exponential backoff, 15:00 EET tomorrow-fetch |
| `calculation.py` | **pure, HA-free** math: weighted avg, simple avg, effect, cheap-electricity ratio. Incremental aggregation, O(n) per update |
| `sensor.py` | SensorEntities for effect + weighted avg per period, cheap-electricity numeric |
| `binary_sensor.py` | Cheap-electricity boolean (read-only `binary_sensor`, see §11.1) |
| `const.py` | period definitions, unit keys, config keys, storage version |

Pure vs. HA-boundary rule: anything importing `homeassistant` stays out of `calculation.py`. That keeps the math testable and Pi-efficient.

## 4. Sensors

Entity ids are English (`consumption_effect`, `weighted_average_price`, `cheap_electricity`); Finnish display names via HA translations (see §11.3).

For **each configured period** (current month always; plus 7/14/30/60-day rolling windows):

| Sensor | Type | Meaning |
|--------|------|---------|
| `consumption_effect` | sensor €/kWh | `average − weighted_average` for the period |
| `weighted_average_price` | sensor €/kWh | consumption-weighted average price for the period |

Plus, relative to the selected **tracking period**:

| Sensor | Meaning |
|--------|---------|
| `cheap_electricity` (binary) | `true` when current spot price < tracking weighted average → consuming now lowers the effect |
| `cheap_electricity_ratio` (numeric 0–1) | `0` when price ≥ weighted avg (linearly grows), `1` when price ≤ 0. Formula: `max(0, min(1, (weighted_avg − price) / weighted_avg))`, with `weighted_avg ≤ 0` → `1` if `price ≤ 0` else `0` |

Attributes: period start/end, resolution, price source, last-fetch time. State stays a plain float; metadata in attributes (HA convention).

## 5. Data flow (one poll)

1. Coordinator fires on the configured interval (1/5/15/30/60 min).
2. **Spot price** resolved:
   - If source = user sensor: read `sensor.*` state (numeric €/kWh) + entity attributes for day-ahead rows if present.
   - If source = sahkotin.fi: serve from cache; refill missing ranges (see §6).
3. **Consumption** resolved (energy sensor primary, power sensor fallback — see §11.2):
   - Energy sensor (cumulative kWh, `device_class: energy`): delta = `state_now − state_at_interval_start`.
   - Power sensor (W/kW, `device_class: power`): integrate `power × dt`.
   - Auto-detect by `device_class`/`unit_of_measurement`; user can override in options.
4. Append one row `{timestamp, price_€/kWh, kWh}` to in-memory history; feed `calculation.py` incremental aggregators (running sums per period, no full re-scan).
5. Coordinator writes results; all sensors update via `CoordinatorEntity`.

History retention: keep at least 60 days of rows in memory; persist aggregated sums (not every row) to `Store` (see §6). On restart, rehydrate sums and resume — avoids recomputing from the recorder on every boot.

## 6. Spot prices: sahkotin.fi, cache & backoff

- **API:** `GET https://sahkotin.fi/prices?start=<ISO-8601>&end=<ISO-8601>[&quarter][&vat][&fix]` — public, **no API key**, free for non-commercial use; Nord Pool day-ahead data served by Pakastin Oy (docs: https://sahkotin.fi/api, see §11.5). The range is `[start, end)` and the response holds *every* interval in it: `{"prices":[{"date":"2026-09-01T21:00:00.000Z","value":…}, …]}` with `date` = interval start (UTC) — so one request fetches all available data for the range, not just "now".
- **Units and flags:** default €/MWh; `fix` → snt/kWh; `vat` → ×1.255 (25.5 % Finnish VAT); `quarter` → 15-minute MTU prices instead of hourly. Convert to €/kWh once, in `prices.py`.
- **VAT basis:** user-selectable (§7), default VAT-inclusive via the `vat` flag. Only that basis reproduces the bill (validated 2026-12-03: September 2026 → 7.153 / 4.991 / 2.162 c/kWh vs bill 7.15 / 4.99 / 2.16; ex-VAT gives 5.70 / 3.98 / 1.72). The cheap-electricity ratio and boolean are scale-invariant and unaffected — see §11.7.
- **Operational quirks:** `Cache-Control: max-age=900` (polling faster than 15 min returns the same bytes — fetch only missing ranges instead); `Content-Type: text/plain` (parse the body as JSON regardless); malformed `start` → HTTP 500 (treat every non-200 as a failed fetch → backoff); a query without `end` redirects (302) to a normalised URL.
- **Terms:** non-commercial use; "normal queries allowed, pointless loading not" — at most one range fetch per poll.
- **Resolution:** hourly or 15-minute, chosen in config; interval boundaries aligned to `Europe/Helsinki`.
- **Tomorrow's prices:** Nord Pool publishes day-ahead around 14:00 EET (on 2026-12-03 only tomorrow's first hour existed at 12:50). Fetch after **15:00 EET** daily, plus whenever a range is missing; the API returns only what exists, so an early fetch is harmless.
- **Cache (HA-native options):**

  | Option | How | Verdict |
  |--------|-----|---------|
  | `Store` in `.storage/` (JSON) | `homeassistant.helpers.storage.Store` with versioned `TypedDict`; persists price rows + aggregated sums | **Chosen** (see §11.4) — built-in, survives restart, no extra dep, Pi-friendly size |
  | HA Recorder statistics (`import_statistics`) | Push rows as long-term statistics | Heavy for 15-min Pi data; pollutes energy dashboard. Reject unless needed |
  | `pathlib` JSON file | Manual read/write | Reinvents `Store`. Reject |
  | In-memory only | RAM dict | Loses everything on restart → wrong averages after boot. Reject |
  | SQLite file | Custom DB | Overkill; `Store` suffices at this volume. Reject |

- **Backoff:** on fetch failure, retry with exponential backoff capped at **15 min** (e.g. 30 s → 1 min → 2 min → … → 15 min cap). While backing off, keep serving stale cached prices and mark sensors `unknown` only when cache has no row for "now".
- **Efficiency:** incremental fetch (only missing ranges), `aiohttp` session from HA helper, no busy-loop; coordinator interval is user-set so Pi CPU stays idle between polls.

## 7. Configuration (config flow)

| Key | Type | Default |
|-----|------|---------|
| Spot source | enum: `sensor` / `sahkotin` | `sahkotin` |
| Spot sensor entity | entity selector (`sensor.*`) | — (required if source = sensor) |
| Consumption entity | entity selector (`sensor.*`) | — (required; auto-detect energy/power) |
| Price resolution | enum: `hourly` / `15min` | `hourly` |
| VAT basis | boolean: prices incl. 25.5 % VAT | `true` (matches the bill) |
| Additional periods | multi-select (subset of 7/14/30/60) | `[30]` |
| Tracking period | single-select from `[current_month] + additional` | `current_month` |
| Update interval | enum: 1/5/15/30/60 min | `15` |

Validation happens in the flow (entity exists, sensor is numeric, resolution matches source integration). Options flow allows changing periods/tracking/interval without re-adding the entry.

## 8. Polling & scheduling

- `DataUpdateCoordinator.update_interval` from config; sensor entities use `CoordinatorEntity` so HA writes state once per poll.
- Separate lightweight **fetch scheduler** for sahkotin.fi: triggers on (a) missing range, (b) 15:00 EET daily, (c) backoff expiry. Reuses the same `aiohttp` session.
- No cron inside the integration beyond `async_track_utc_time_change` for the 15:00 trigger.

## 9. Error handling & availability

- Fetch failures → exponential backoff, stale cache served, `UpdateFailed` raised only when no data at all.
- Sensor unavailable (unknown station) → coordinator marks entities unavailable, logs once per failure (not per poll).
- Invalid sensor state (`unknown`/`unavailable`/non-numeric) → skipped row, not a crash.
- Month rollover at 00:00 Helsinki time: archives previous month's sums, resets aggregators.
- DST: interval boundaries start from HA's local midnight (`Europe/Helsinki` via `zoneinfo`), not UTC arithmetic. Keep row timestamps themselves as **UTC-aware instants**: Python compares the two instants of the fall-back hour as equal when they carry a Helsinki tzinfo, so local-aware datetimes must never be dict keys or equality operands.

## 10. Testing & CI

- `pytest`, **100% coverage gate**, `ty` strict, `ruff` check+format, `pip-audit`, `hassfest` — all in GitHub Actions.
- Validation: real price + consumption fixtures per billing month, compared against the bill (`tests/fixtures/<month>.expected.json`; layout in `AGENTS.md` → Testing rules).
- Edge tests: month boundary, DST shift, zero consumption, negative spot prices, backoff timing (fake clock), sensor `unknown` states.
- Release: green CI on `main` → automatic GitHub release / HACS version bump via `manifest.json` version.

## 11. Decisions (confirmed)

1. **Cheap-electricity entity type: `binary_sensor`** (read-only on/off). `switch` rejected — no control semantics needed.
2. **Consumption: energy sensor primary.** Auto-detect via `device_class`; power sensor (`W`/`kW`) supported as fallback via `power × dt` integration (integration error accepted).
3. **Naming: English entity ids** (`consumption_effect`, `weighted_average_price`, `cheap_electricity`, `cheap_electricity_ratio`) with Finnish friendly names via translations.
4. **Cache: `Store` JSON** in `.storage/` (versioned `TypedDict`). Recorder statistics rejected.
5. **sahkotin.fi: no API key; tomorrow fetch after 15:00 EET** daily. Replaces api.spot-hinta.fi, which stopped answering every endpoint in December 2026.
6. **Python/HA floor: HA 2026.12 → Python ≥ 3.14.2.** Drives syntax, `ty` rules, `hassfest` version.
7. **VAT basis: user-selectable, default VAT-inclusive (25.5 %, the `vat` flag)** so the sensors match the bill by default. Confirmed 2026-12-03.
