# IMPLEMENTATION.md — Kulutusvaikutus build plan

Phased, vertical-slice-first plan. Source of truth for product/design remains `AGENTS.md` + `ARCHITECTURE.md`; this file sequences the work.

**Confirmed assumptions:** vertical-slice-first · user supplies real CSV fixtures · Marketplace + GitHub release distribution · domain `kulutusvaikutus` · HA 2026.12 floor.

## Phase 0 — Repo + toolchain bootstrap (½ day)

**Status: done 2026-12-03** (CI green; `config_flow` flips to `true` in Phase 2).

Deliverables:
- `pyproject.toml` (`uv`), `ruff` + `ty` (strict), `pytest`/`pytest-asyncio` config, coverage gate 100%.
- `custom_components/kulutusvaikutus/manifest.json` (domain, version `0.1.0`, `config_flow` — `false` until Phase 2 adds `config_flow.py`, hassfest rejects the promise without the file — `iot_class`, `integration_type`) + minimal `__init__.py` so `hassfest` passes on an empty shell.
- `.github/workflows/ci.yml`: tests → audit → lint → type check → hassfest (already green on empty shell).
- `hacs.json` (`zip_release` + `filename`) for the Marketplace install.

Exit: `uv sync && uv run pytest && uv run ruff check . && uv run ty check` all green.

## Phase 1 — Pure calculation core (2–3 days, do first)

**Status: done 2026-12-03** (25 tests, 100 % branch coverage, bill reproduced).

Files:
- `custom_components/kulutusvaikutus/calculation.py` (NO HA imports): `PriceRow(timestamp, price, kwh)`, `PeriodAggregator` (running `sum_price`, `sum_price_kwh`, `sum_kwh`, `count`), `effect()`, `weighted_average()`, `simple_average()`, `cheap_ratio()`, `cheap_bool()`. Handles zero-consumption (→ `None`/`unknown`), negative prices, ≤0 weighted avg edge.
- `custom_components/kulutusvaikutus/const.py`: period defs (current month, 7/14/30/60), resolution enum, timezone.
- `tests/test_calculation.py` + `tests/fixtures/` — one triplet per month: `<month>.csv` (Datahub consumption export), `<month>.prices.csv` (sahkotin.fi, €/kWh), `<month>.expected.json` (bill values); layout documented in `AGENTS.md` → Testing rules. Edge: DST March/October, month rollover, 15min vs hourly, empty window.
- `tests/conftest.py`.

Exit: 100% coverage on `calculation.py`, CSV validation matches reference, no HA deps (`grep homeassistant` empty). **Gate before any HA work.**

## Phase 2 — HA scaffolding: config flow + entities (2–3 days)

**Status: done 2026-12-03** (51 tests, 100 % coverage, hassfest green). Deviations found while building: HA 2026.10+ wants `probatio` schemas (not `voluptuous`), `async_setup_entry` must return `bool`, entity object ids are derived by HA from the English entity names, and the test harness `pytest-homeassistant-custom-component` pins the HA release it tests against (2026.10.4 today). The coordinator's sampling hook `_async_sample()` returns `None` until Phase 3 resolves prices and consumption.

Files:
- `config_flow.py` (UI wizard + options): spot source (sensor vs sahkotin), entity selectors, resolution (hourly/15min), VAT basis (default incl. 25.5 %), additional periods (default `[30]`), tracking period, update trigger (`realtime`/`1wh`/`10wh`/`100wh`/`1kwh`/`price_period`). Validation in flow.
- `sensor.py` (English ids: `consumption_effect`, `weighted_average_price`, `cheap_electricity_ratio`), `binary_sensor.py` (read-only `cheap_electricity`), `coordinator.py` + `__init__.py` (`async_setup_entry`/`async_unload_entry`, `runtime_data`).
- Coordinator emits full period result set per poll; entities are `CoordinatorEntity`, state written once.
- `translations/` (FI + EN) for English-id Finnish names.

Exit: installable in HA dev, config flow completes, sensors show values against a stub coordinator; hassfest green; config-flow tests mocked (no network).

## Phase 3 — Spot price client + cache (2–3 days)

**Status: done 2026-12-03** (80 tests, 100 % coverage). Deviations: the `Store` persists price rows only — the aggregated sums follow in Phase 4; the daily tomorrow-fetch is a point-in-time timer for the next 15:00 Helsinki (DST-correct) rather than a fixed UTC hour; the user-sensor spot source applies no VAT conversion. Confirmed with the maintainer: the poll interval may not exceed the price interval (enforced in the flow), and there is no backfill of the month from statistics or the recorder.

Files:
- `prices.py`: sahkotin.fi client (public GET, no key; endpoint, flags, units and quirks in `ARCHITECTURE.md` §6) — fetch **all available data** per range, interval-aligned to `Europe/Helsinki`. User-sensor mode reads numeric state (€/kWh). Exponential backoff capped 15 min (fake-clock tested). Tomorrow fetch after 15:00 EET via `async_track_utc_time_change`.
- Cache: HA `Store` (`.storage/`, versioned `TypedDict`) persisting cached price rows + aggregated sums (not full recorder history). Serve stale on failure; `unknown` only when no row for "now". Incremental fetch (missing ranges only).
- Consumption resolver: a cumulative energy sensor (`device_class: energy`, kWh/Wh delta math; removed the fallback in issue #5). Auto-detect via `device_class`/unit.
- `tests/test_prices.py` (mock `aiohttp`, fake clock) + coordinator integration tests (invalid/`unknown` states, DST boundaries).

Exit: 100% coverage on `prices.py`/`coordinator.py`; backoff path covered; no recorder writes; Pi-friendly (no full re-scan).

## Phase 4 — Lifecycle hardening (1–2 days)

**Status: done 2026-12-03** (86 tests, 100 % coverage; cold-start restore is a test). Decisions taken with the maintainer: period sums are kept per Helsinki day in the `Store` (≤ 62 day records) and the windows are day-aligned (today plus N−1 days); the previous month's figures are attributes on the current-month sensors; setup reports `ConfigEntryNotReady` until the consumption sensor is an energy sensor. Still open: the 24 h soak test on a Raspberry Pi.

- Month rollover (archive + reset aggregators), DST handling via `zoneinfo`, rehydration of sums from `Store` on restart.
- Startup error budget: `UpdateFailed` only when no data at all; log-once per failure; unavailable → coordinator unavailable.
- Refresh triggers replace the poll interval (issue #7): the meter's value trigger, the price-period boundary timer and the price sensor; the running interval is published as a provisional row.
- Docs: `README.md` (install via the Marketplace, config walkthrough, sensor list), `manifest.json` version bump flow.

Exit: cold-start test restores correct averages; manual HA soak test on Pi for 24h stable.

## Phase 5 — Release pipeline (1 day)

**Status: done 2026-12-03.** The destination is the Marketplace, from a GitHub link (custom repository); a catalog entry (`hacs/default`) is skipped by maintainer decision. The repository carries an MIT LICENSE. The first release is tagged `v0.1.0`.

- `.github/workflows/release.yml`: on `v*` tag or `release: published` — re-run CI gate, zip `custom_components/kulutusvaikutus`, attach as release asset, stamp version from `manifest.json`.
- GitHub release notes template. A catalog listing would also need an OSI-approved `LICENSE` file (none in the repo yet).
- Tags: `v0.1.0` (first Marketplace version), then semver.

Exit: tag push → green CI → release asset visible; install via the Marketplace end-to-end verified.

## Test matrix (every phase)

| Area | Cases |
|------|-------|
| Math (Phase 1) | effect/weighted/average, zero-kWh, negative price, cheap ratio ramp, DST, month boundary |
| API (Phase 3) | success, partial range, 429/5xx → backoff, stale serve, tomorrow fetch |
| HA (Phases 2–4) | config validation, platform setup/unload, entity availability, `unknown` states |