# ARCHITECTURE.md — Kulutusvaikutus

Home Assistant custom integration that calculates **kulutusvaikutus** (Finnish electricity-contract effect) in realtime and exposes it as sensors.

> Status: design document. This file, together with `AGENTS.md`, is the complete specification (product + design + build rules). No separate project-spec file exists. Section 11 records decisions confirmed with the maintainer.

## 1. Domain

Product requirement (normative):

- Kulutusvaikutus is a Finnish electricity-contract type: **consumption-weighted average spot price − average spot price** for the same period, signed as on the bill: negative when consumption sat in the cheap hours, i.e. a credit.
- Billing period is always a full calendar month; values reset on the 1st (Europe/Helsinki).
- Sensors per period (§4): consumption effect + consumption-weighted average price. Periods: current day and current month always; last 7/14/30/60 days configurable (default preselect 30).
- Cheap electricity (§4): boolean driven by current spot vs. tracking-period weighted average.
- Spot prices: user-supplied HA sensor (numeric €/kWh) or fetched from [sahkotin.fi](https://sahkotin.fi/api) — fetch all available data, cache, exponential backoff capped at 15 min, fetch tomorrow after 15:00 EET.
- Config options: spot source, price resolution (1h / 15min), price unit (`eur` / `cent`, §11.17), VAT basis, additional periods, tracking period, update trigger (`realtime` / `1wh` / `10wh` / `100wh` / `1kwh` / `price_period`, §11.15). See §7. Must run efficiently on Raspberry Pis.

Formula used for a period:

$$
\begin{aligned}
\text{kulutusvaikutus} &= \overline{\text{price}}_{\text{kWh-weighted}} - \overline{\text{price}}_{\text{simple}} \\
\overline{\text{price}}_{\text{kWh-weighted}} &= \frac{\sum_i \text{price}_i \times \text{kWh}_i}{\sum_i \text{kWh}_i} \\
\overline{\text{price}}_{\text{simple}} &= \frac{\sum_i \text{price}_i}{n} \quad \text{over every interval in the period}
\end{aligned}
$$

- Units: €/kWh for both terms and the difference, inside the math and the `Store`; the entities may display c/kWh (§7, §11.17).
- Zero-consumption periods: the weighted average is undefined → the sensor state is `unknown`, never a division by zero.
- Sign: the sensors use the bill's sign (§11.14): a saving shows as a negative credit, e.g. −0.0216 €/kWh for a bill line of −2.16 c/kWh.

## 2. System overview

```text
┌──────────────────────── Home Assistant ────────────────────────┐
│                                                                │
│  ┌─────────────────┐   ┌──────────────┐   ┌────────────────┐  │
│  │ coordinator.py  │──▶│ calculation  │   │ sensor.py      │  │
│  │ (triggers)      │   │ .py (pure)   │◀──│ (entities)     │  │
│  └────┬──────┬─────┘   └──────────────┘   └────────────────┘  │
│       │      │                                                 │
│       ▼      ▼                                                 │
│  prices.py   HA entity registry                                │
│  (sahkotin  │                                                 │
│   .fi client)│                                                 │
└──────┬───────┴──────────────────────────────────────────────────┘
       │ HTTPS
       ▼
sahkotin.fi/prices  (+ optional user spot/consumption sensors via HA state machine)
```

- **This is a HA integration, not a Supervisor addon** (per maintainer correction). It runs inside HA's process, so no Docker, no MQTT broker, no separate REST server.
- One **config entry** = one contract setup (`async_setup_entry`); its `runtime_data` holds the coordinator, which owns the price source.
- All sensors share a single `DataUpdateCoordinator` to avoid N polls and duplicate state writes.

## 3. Components

| File | Responsibility |
|------|----------------|
| `__init__.py` | `async_setup_entry` / `async_unload_entry`; build coordinator, forward platforms. `async_migrate_entry` upgrades a stored entry to version 2 (§11.15). `async_remove_entry` deletes the entry's stored day sums |
| `manifest.json` | domain, name, version, `codeowners`, `documentation`, `issue_tracker`, `config_flow`, `iot_class`, `integration_type`, `categories` (what hassfest and the Marketplace review read) |
| `config_flow.py` | UI wizard + options flow (see §7) |
| `coordinator.py` | `DataUpdateCoordinator[KulutusvaikutusData]`; owns the refresh triggers and the daily 15:00 prefetch timer (§8), folds finished intervals, publishes one result set |
| `prices.py` | sahkotin.fi client, cache, exponential backoff, or the user's price sensor |
| `calculation.py` | **pure, HA-free** math: weighted avg, simple avg, effect, cheap-electricity boolean. Running sums, O(1) per folded interval |
| `sensor.py` | SensorEntities for effect + weighted avg per period, plus the opt-in effective price |
| `binary_sensor.py` | Cheap-electricity boolean (read-only `binary_sensor`, see §11.1) |
| `const.py` | period definitions, unit keys, config keys |

Pure vs. HA-boundary rule: anything importing `homeassistant` stays out of `calculation.py`. That keeps the math testable and Pi-efficient.

## 4. Sensors

Entity ids are English (`consumption_effect`, `weighted_average_price`, `cheap_electricity`); Finnish display names via HA translations (see §11.3). The current-day sensors always exist next to the current-month ones (§11.16). A window that is deselected in the options has its sensors disabled in the registry (`disabled_by=integration`), so they keep their history and come back when the window is selected again; an entity the user disabled stays disabled (`sensor._async_sync_disabled`).

Object ids are generated by HA from the English entity names (`sensor.kulutusvaikutus_consumption_effect_last_7_days`), so they stay English whatever the UI language; the names themselves are translated.

For **each configured period** (the current month and the current day always; plus 7/14/30/60-day rolling windows):

| Sensor | Type | Meaning |
|--------|------|---------|
| `consumption_effect` | sensor €/kWh or c/kWh | `weighted_average − average` for the period, signed as on the bill |
| `weighted_average_price` | sensor €/kWh or c/kWh | consumption-weighted average price for the period |
| `effective_price_current_month` | sensor €/kWh or c/kWh | opt-in (§11.20): the contract's base price + the current month's consumption effect — the price the bill charges per kWh |

The unit follows the `price_unit` option (§7): the math and the `Store` always stay in €/kWh, only the entities scale (×100 for cents, 2 decimals instead of 4) and carry `price_unit` in their attributes.

Plus, relative to the selected **tracking period**:

| Sensor | Meaning |
|--------|---------|
| `cheap_electricity` (binary) | `true` when current spot price < tracking weighted average → consuming now lowers the effect |

Attributes: period start/end, kWh and intervals of the period, resolution, VAT basis, price source and unit, last update. The two real current-month sensors (not the derived effective price) also carry `previous_month*` and `monthly`: the finished months of the 12-month history as rows (`month`, `kwh`, `effect`, `weighted_average`, `simple_average`) for dashboard charts (§11.21) — the derived sensor would only multiply the per-refresh recorder cost of those rows. State stays a plain float; metadata in attributes (HA convention).

## 5. Data flow (one refresh)

1. A refresh runs on one of the triggers in §8 (meter value trigger, price-period boundary, price sensor).
2. **Spot price** resolved:
   - If source = user sensor: read `sensor.*` state (numeric €/kWh).
   - If source = sahkotin.fi: serve from cache; refill the missing range (see §6).
3. **Consumption** of the interval that just ended, from a cumulative energy meter (see §11.2):
   - Energy sensor (cumulative, unit `kWh`, `Wh` or `MWh`): delta = `reading at the interval boundary − reading at the previous boundary`; a reading below the previous one means the meter reset and counts from zero.
   - Auto-detect from `unit_of_measurement` (entity registry, then state attributes): the unit is what decides, so `device_class: energy` is the normal case but neither required (a bare `unit: Wh` sensor works) nor sufficient (device_class `energy` with another unit is rejected). Re-detected on every interval start while the sensor is not usable. An interval without a usable reading still folds its price with zero kWh, because every interval belongs to the simple average; only its consumption is lost, and a meter that was away at the interval start is measured from its first reading after it. One warning per cause, never a crash.
4. The first refresh of a new interval only opens it (records the reading). Every later refresh finalizes each interval that has ended since the previous one: price (sahkotin.fi cache, or the user sensor's latest sample taken inside that interval) and kWh become one `PriceRow {interval_start, price_€/kWh, kWh}` that is folded into the `calculation.py` aggregators (running sums per period, no full re-scan). Zero consumption still yields a row, because every interval belongs to the simple average. A poll that missed several intervals takes the meter delta once and splits it evenly between them (the split assumes even power), while a gap longer than a day is folded not at all, so a clock step cannot walk thousands of price lookups. The interval still running is published as a **provisional row** (`reading now − reading at the interval start`): the period figures move while the meter moves, and the boundary refresh replaces it with the final row computed from the same two readings, so nothing is counted twice (§11.15). Its price joins the *simple* average weighted by the share of the interval that has elapsed (§11.18), so a price turn neither drops the effect nor steps it when the row closes. `previous_month` uses finished rows only.
5. Coordinator writes results; all sensors update via `CoordinatorEntity`.

No backfill: a fresh install's billing month counts from its first refresh (§11.10); a restart resumes from the stored day sums instead.

Bookkeeping: every row is folded into the running sums of its Helsinki calendar day (`DaySums`); the current day is today's record, the current month is the sum of this month's days and a window of N days is the sum of today's and the previous N−1 days (day-aligned, §11.11). The day records are persisted to `Store` (≤ ~400 records, the 12-month history; 15 s delayed save, flushed on unload) and rehydrated on restart, so a restart resumes with the same figures. Day records are kept for twelve months, so the monthly history can sum the finished months (§11.21); nothing is recomputed from the recorder. §11.10 still holds: a *fresh* install counts from its first refresh. A VAT-basis change rescales the stored sums (§11.22); a resolution change discards them.

## 6. Spot prices: sahkotin.fi, cache & backoff

- **API:** `GET https://sahkotin.fi/prices?start=<ISO-8601>&end=<ISO-8601>[&quarter][&vat][&fix]` — public, **no API key**, free for non-commercial use; Nord Pool day-ahead data served by Pakastin Oy (docs: https://sahkotin.fi/api, see §11.5). The range is `[start, end)` and the response holds *every* interval in it: `{"prices":[{"date":"2026-09-01T21:00:00.000Z","value":…}, …]}` with `date` = interval start (UTC) — so one request fetches all available data for the range, not just "now".
- **Units and flags:** default €/MWh; `fix` → snt/kWh; `vat` → ×1.255 (25.5 % Finnish VAT); `quarter` → 15-minute MTU prices instead of hourly. Convert to €/kWh once, in `prices.py`.
- **VAT basis:** user-selectable (§7), default VAT-inclusive via the `vat` flag. Only that basis reproduces the bill (validated 2026-12-03: September 2026 → 7.153 / 4.991 / 2.162 c/kWh vs bill 7.15 / 4.99 / 2.16; ex-VAT gives 5.70 / 3.98 / 1.72. October 2026, the month with a 25-hour fall-back day, matches the same way: 4.771 / 4.036 / −0.735 vs bill 4.77 / 4.04 / −0.74). The cheap-electricity boolean is scale-invariant and unaffected — see §11.7.
- **Operational quirks:** `Cache-Control: max-age=900` (fetching the same range again within 15 min returns the same bytes — fetch only missing ranges instead, and never re-ask within 15 min for an interval that came back empty); `Content-Type: text/plain` (parse the body as JSON regardless); every non-200 is a failed fetch → backoff.
- **Terms:** non-commercial use; "normal queries allowed, pointless loading not" — one range fetch per refresh at most, for a range the cache lacks.
- **Resolution:** hourly or 15-minute, chosen in config; interval boundaries aligned to `Europe/Helsinki`.
- **Tomorrow's prices:** Nord Pool publishes day-ahead around 14:00 EET (on 2026-12-03 only tomorrow's first hour existed at 12:50). The coordinator prefetches 48 hours ahead at setup and once a day at **15:00 Helsinki time plus up to 10 random minutes** (an `async_track_point_in_utc_time` timer armed for the next local 15:00 + `_fetch_jitter()`, re-armed daily — DST-correct, unlike a fixed UTC hour); the spread keeps independent installations from fetching in the same second; any interval the cache still lacks is fetched lazily by `async_price` (§8). The API returns only what exists, so an early fetch is harmless.
- **Cache: HA's `Store`** in `.storage/` (JSON, versioned `TypedDict`), holding the price rows — built-in, survives restart, no extra dependency, Pi-friendly size (§11.4). Rejected: recorder statistics (`import_statistics`), a hand-rolled JSON file, a RAM dict, SQLite.

- **Backoff:** on fetch failure, retry with exponential backoff capped at **15 min** (e.g. 30 s → 1 min → 2 min → … → 15 min cap). The delay carries **0.8–1.0 jitter** so installations that failed together do not retry in lockstep, and the cap is applied before the jitter so the wait never exceeds 15 min. While backing off, keep serving stale cached prices and mark sensors `unknown` only when cache has no row for "now". The same 15 min throttles the *lazy* fetch of an interval that came back with no row: an empty 200 is not a failure, but re-asking within sahkotin.fi's `max-age=900` window only returns the same bytes. The daily prefetch is not subject to that empty-answer throttle, but it does respect a pending failure backoff and makes no request while backing off: a prefetch that fires inside one is skipped, and the missing intervals fall to the lazy `async_price` fetch.
- **Efficiency:** incremental fetch (only missing ranges), `aiohttp` session from HA helper, no busy-loop; a refresh costs O(days) aggregation (≤ ~400 day records) plus cache lookups, and the trigger decides how often one is needed. Prices are kept for 60 days in the `Store`; the day sums are persisted and rehydrated separately (§5).
- **One cache per configuration** (§11.19): every entry with the same resolution and VAT basis shares one `SahkotinSource` from `hass.data` — `.storage/kulutusvaikutus_prices_<resolution>_<vat|novat>`, one prefetch stream and one backoff. Concurrent callers serialise through one `asyncio.Lock` that covers the `Store` load and the fetch, so entries setting up together make one request and a restart serves the saved rows instead of refetching the range. The per-entry files of earlier versions are left behind as dead caches; they hold nothing that cannot be refetched.
- **User sensor as source:** the integration reads the sensor's numeric state on every refresh and applies no VAT or unit conversion — the sensor's values are used as €/kWh as they are.

## 7. Configuration (config flow)

Source and entities live in `entry.data`; everything below lives in `entry.options`.

| Key (`options` unless noted) | Type | Default |
|-----|------|---------|
| `spot_source` (data) | enum: `sahkotin` / `sensor` | `sahkotin` |
| `spot_entity_id` (data) | entity selector (`sensor.*`) | — (required if source = sensor) |
| `consumption_entity_id` (data) | entity selector (`sensor.*`) of an energy sensor | — (required; the flow rejects a sensor that is not an energy sensor) |
| `resolution` | enum: `hourly` / `15min` | `hourly` |
| `price_unit` | enum: `eur` / `cent`, the unit the price sensors and their price attributes show | `eur` |
| `vat` | boolean: prices incl. 25.5 % VAT | `true` (matches the bill) |
| `additional_periods` | multi-select of period ids (`7d`, `14d`, `30d`, `60d`) | `["30d"]` |
| `tracking_period` | one of `current_month` or the selected additional periods | `current_month` |
| `update_trigger` | enum: `realtime` / `1wh` / `10wh` / `100wh` / `1kwh` / `price_period` (lower case, they double as translation keys) | `10wh` |
| `effective_price` | boolean: show the effective-price sensor (§11.20) | `false` |
| `base_price` | the contract's base price (perushinta) in c/kWh, 0–100 with 0.01 steps; required when `effective_price` is on | — |

Validation happens in the flow (the entity exists and is numeric, the consumption sensor is an energy sensor, the tracking period is the current month or one of the additional periods, and a base price is given when the effective price is enabled). The options flow edits everything except the source and entities; saving it reloads the entry.

## 8. Refresh triggers & scheduling

- `DataUpdateCoordinator.update_interval = None`: nothing polls on a timer. Three triggers drive `async_refresh()`:
  1. **Value trigger** on the consumption entity (`update_trigger`, §7): `realtime` on any change, or a change of at least 1 Wh / 10 Wh / 100 Wh / 1 kWh (`1wh` … `1kwh`) since the last refresh (measured as an absolute step, so a meter reset also fires); `price_period` disables it. `realtime` refreshes at most once per second.
  2. **Price-period boundary**: an `async_track_point_in_utc_time` timer on `interval_start(now) + interval` (UTC arithmetic, DST-correct), always — regardless of the setting; it re-arms in a `finally`, so a failing refresh does not stop the chain.
  3. **Price sensor** (sensor source only): any state change of the user's spot sensor. The price axis is not a value trigger.
- Sensor entities use `CoordinatorEntity`, so HA writes their state once per refresh.
- Separate lightweight **fetch scheduler** for sahkotin.fi: initial prefetch at setup, the daily 15:00 EET timer (plus up to 10 min jitter, §6), and the lazy fetch inside `async_price` when the cache lacks an interval. Reuses the same `aiohttp` session; one fetch at a time per shared source (§11.19).

## 9. Error handling & availability

- Fetch failures → exponential backoff, stale cache served; a refresh that raises marks the entities unavailable (`last_update_success = False`) until the next successful one, and the source logs the failure.
- Invalid sensor state (`unknown`/`unavailable`/non-numeric) → the interval folds with zero kWh, not a crash (one warning per cause, not per refresh).
- The running interval is provisional: its row is replaced by the final row at the boundary. Both its price and its count enter the simple average by elapsed share (§11.18), so nothing jumps at the turn or when it closes.
- Month rollover at 00:00 Helsinki time needs no reset: the current month is recomputed from the day records by month, and the previous month's days are retained as the archive (`previous_month`, `previous_month_effect`, `previous_month_weighted_average_price`, `previous_month_kwh` on the current-month sensors).
- The current price is read from the price source for the interval being sampled, so the cheap-electricity binary sensor works right after a restart.
- Setup raises `ConfigEntryNotReady` until the consumption sensor is an energy sensor; Home Assistant retries with growing intervals.
- DST: interval boundaries start from HA's local midnight (`Europe/Helsinki` via `zoneinfo`), not UTC arithmetic. Keep row timestamps themselves as **UTC-aware instants**: Python compares the two instants of the fall-back hour as equal when they carry a Helsinki tzinfo, so local-aware datetimes must never be dict keys or equality operands.

## 10. Testing & CI

- `pytest`, **100% coverage gate**, `ty` strict, `ruff` check+format, `pip-audit`, `hassfest` and the HACS action (`validate.yml`, the check set the Marketplace catalog review runs) — all in GitHub Actions.
- Validation: real price + consumption fixtures per billing month, compared against the bill (`tests/fixtures/realdata-<YYYY-MM>.expected.json`; layout in `AGENTS.md` → Testing rules).
- Edge tests: month boundary, DST shift, zero consumption, negative spot prices, backoff timing (fake clock), sensor `unknown` states, the refresh triggers (threshold, 1 s cap, boundary re-arm after a failed refresh, a meter event without a reading).
- Release: green CI on `main` → GitHub release / Marketplace update via the `manifest.json` version.

## 11. Decisions (confirmed)

1. **Cheap-electricity entity type: `binary_sensor`** (read-only on/off). `switch` rejected — no control semantics needed.
2. **Consumption: an energy sensor only** (issue #5, 2026-12-04). Auto-detected by unit (`kWh`, `Wh`, `MWh`); the config flow rejects any other sensor, so the only way kWh enters the math is a meter's own readings.
3. **Naming: English entity ids** (`consumption_effect`, `weighted_average_price`, `cheap_electricity`) with Finnish friendly names via translations.
4. **Cache: `Store` JSON** in `.storage/` (versioned `TypedDict`). Recorder statistics rejected.
5. **sahkotin.fi: no API key; tomorrow fetch after 15:00 EET** daily. Replaces api.spot-hinta.fi, which stopped answering every endpoint in December 2026.
6. **Python/HA floor: HA 2026.12 → Python ≥ 3.14.2.** Drives syntax, `ty` rules, `hassfest` version.
7. **VAT basis: user-selectable, default VAT-inclusive (25.5 %, the `vat` flag)** so the sensors match the bill by default. Confirmed 2026-12-03.
8. **Cheap electricity is a boolean only** (issue #24, 2026-12-05): the numeric 0–1 ratio sensor is removed outright, with no deprecation period — users who want a ramp build their own template sensor from the binary sensor's `current_price` and `weighted_average` attributes. The boolean keeps the rule confirmed 2026-12-03: `current price < tracking-period weighted average`, which is scale-invariant and correct for either sign of the average (the earlier `weighted_avg ≤ 0` rule called any negative price cheap even when it sat above a negative average).
9. **Poll interval ≤ price interval.** Superseded by §11.15: there is no poll interval left to constrain.
10. **No backfill:** a fresh install counts from its first refresh; nothing is read from the recorder or statistics. A restart restores the integration's own persisted day sums (§11.11). Confirmed 2026-12-03, and reaffirmed for issue #21 (2026-12-06): a backfill could only ever be truthful at **hourly** resolution, because HA's long-term statistics are hourly while the 5-minute rows die with the recorder purge (default 10 days) and splitting an hour's kWh into quarters would invent data. Hourly spot pricing is itself being phased out in favour of 15-minute market time units, so a feature restricted to hourly rows would be obsolete before it shipped; backfilled values also cannot enter HA long-term statistics (a custom integration may only import with `source == "recorder"` or a `domain:name` id), so the visible gain would be a single state jump at setup. A mid-month install is handled by starting the integration on the 1st or noting the partial month, not by backfilling.
11. **Daily sums, day-aligned windows:** periods are sums of Helsinki-day records persisted in the `Store`; the records are kept for twelve months so the `monthly` attribute can chart finished months (§11.21); a window of N days covers today and the N−1 days before it. Confirmed 2026-12-03.
12. **Previous month as attributes** on the current-month sensors, not as extra sensors. Confirmed 2026-12-03.
13. **`ConfigEntryNotReady` until the consumption sensor is usable** (an energy sensor). Confirmed 2026-12-03.
14. **Sign follows the bill:** `kulutusvaikutus = weighted_average − average`, so a saving is negative, as on the bill (issue #1; reverses the original definition). Confirmed 2026-12-03.
15. **Value trigger instead of a poll interval** (issue #7, 2026-12-04): `realtime | 1wh | 10wh | 100wh | 1kwh | price_period`, default `10wh`; the price-period boundary always refreshes; `realtime` is capped at one refresh per second; entries created before this carry `update_interval` and are migrated to `1kwh` (entry version 2). The running interval is published as a provisional row, so the sensors move between boundaries. Supersedes §11.9 (the old poll-slower-than-price rule).
16. **Current-day period** (maintainer request, 2026-12-04): the sensor pair exists for today next to the current month, always and without a config key; "today" is the Helsinki calendar day, so the day sensors reset at local midnight. The month keeps the earlier days, and the row before a month boundary lands in `previous_month`.
17. **Price unit is a display option** (maintainer request, 2026-12-04): `price_unit` ∈ `eur` / `cent`, default `eur`; the sensors, the cheap-electricity attributes and the previous-month archive scale together, while the calculation and the persisted day sums stay in €/kWh. `c/kWh` is unknown to the recorder's unit conversion, so switching the unit suppresses long-term statistics until the old ones are deleted (Developer tools → Statistics); the integration's own `Store` is unaffected. The README documents the step.
18. **The running interval enters the simple average by elapsed time** (maintainer request, 2026-12-04): its full price would otherwise land in `Σ prices / count` the moment the price changes, dropping the effect by `Δprice / count` and then letting it climb back — visible as a sawtooth on the day sensor. `PeriodAggregator.from_row(row, share)` weights the running row's price and count by `share = elapsed / interval`, which is 0 at the turn and 1 when the row closes, so the curve is continuous and matches the final row exactly.
19. **The sahkotin.fi cache is shared by all entries** (maintainer request, 2026-12-04): one `SahkotinSource` per `(resolution, vat)` pair lives in `hass.data` (`DATA_PRICE_SOURCES`), stored as `.storage/kulutusvaikutus_prices_<resolution>_<vat|novat>`; several instances therefore cost one cache, one prefetch and one backoff stream. The user's price sensor stays per entry, since it reads an entity.
20. **Effective price is an opt-in contract sensor** (issue #22, 2026-12-06): `effective_price = base price (perushinta) + kulutusvaikutus`, one sensor for the current month only (the billing period). The base price is entered in c/kWh exactly as the contract states it (7.99), stored unchanged in `options`, and divided by 100 only for the €/kWh math; no VAT flag or price source applies to it. The sensor is displayed in `price_unit` like the other price sensors, carries the `base_price` attribute in that unit, and exists only while `effective_price` is on. The base price is a contract term, not part of the kulutusvaikutus definition — `calculation.py` stays untouched, and no other sensor gains the base price. Statistics follow §11.17.
21. **Twelve months of day records, a `monthly` attribute for charts** (maintainer request, 2026-12-07): the day records are retained for twelve calendar months instead of the ~62 days the windows and the previous-month archive need, so finished months can be summed exactly. The two real current-month sensors expose them as `monthly` — a list of `{month, kwh, effect, weighted_average, simple_average}` in the display unit, oldest first, the current month excluded — which a dashboard can plot without statistics (HA's long-term statistics cannot give a month's final running average: `state` is empty for measurement sensors). Cost of the retention: ~400 JSON rows in the `Store`, a dict scan per refresh, and nothing else; the previous-month archive and every window still come from the same records.
22. **A VAT-basis change rescales the stored day sums instead of discarding them** (2026-12-09): VAT-inclusive prices are exactly the ex-VAT ones times 1.255, so `async_load` multiplies `sum_price` and `sum_price_kwh` of every stored day when the `vat` option differs from the stored flag; kWh and counts stay. A user's price sensor carries no VAT flag, so flipping the switch on such an entry leaves the sums untouched. A resolution change still discards the days, because a quarter-hour day counts four times in the simple average.
