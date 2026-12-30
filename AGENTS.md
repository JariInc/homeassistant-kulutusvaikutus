# AGENTS.md — Kulutusvaikutus

This file + `ARCHITECTURE.md` are the complete working contract for agents: how to build, test and ship. There is no separate project spec file — use these two docs as the source of truth, and do not add one.

## What it is

Home Assistant **custom integration** (not a Supervisor addon) that calculates Finnish electricity-contract *kulutusvaikutus* in realtime and exposes it as HA sensors. Lives under `custom_components/kulutusvaikutus/`.

Kulutusvaikutus = simple average spot price subtracted from the consumption-weighted average spot price, per billing period (always full calendar month). It is signed as on the bill: negative when consumption sat in the cheap hours (a credit).

## Product requirements (summary)

Full detail in `ARCHITECTURE.md`. If unsure, prefer the behavior below.

- **Definition:** `kulutusvaikutus = consumption-weighted average spot price − average spot price` per period, in €/kWh, signed as on the bill (negative = credit). Billing period is a full calendar month, resetting on the 1st (Europe/Helsinki).
- **Sensors (per period):** consumption effect + consumption-weighted average price. Periods: current day and current month (always) plus configurable last 7/14/30/60 days (default additional period: 30). All entities sit on one device per entry.
- **Effective price (opt-in):** contract base price (perushinta) + the current month's effect, one sensor for the billing month (`ARCHITECTURE.md` §11.20).
- **Cheap electricity:** a boolean only, `true` when the current spot price < the tracking period's weighted average (`ARCHITECTURE.md` §11.8).
- **Spot price:** either a user-supplied HA sensor (numeric state, €/kWh) or fetched from [sahkotin.fi](https://sahkotin.fi/api) (fetch all available data, cache it, exponential backoff to 15 min, fetch tomorrow after 15:00 EET).
- **Config options:** spot source (sensor vs. sahkotin.fi), price resolution (1h vs. 15min), price unit (`eur` €/kWh vs. `cent` c/kWh, display only), VAT basis (incl. 25.5 % by default), additional periods, tracking period (one of additional or current month), update trigger (`realtime` / `1wh` / `10wh` / `100wh` / `1kwh` / `price_period`; a price-period turn always refreshes; the running interval shows as a provisional row).
- **Raspberry Pi:** calculation must be efficient (incremental aggregation, no full re-scan per refresh).

## Stack

- **Python:** Same version as Home Assistant's minimum — HA 2026.12 → Python ≥ 3.14.2 (`requires-python` in `pyproject.toml`, `.python-version` 3.14). Check `hassfest` / HA core requirements before adding syntax.
- **Package manager:** `uv` (`uv sync`, `uv run`, `uv add`). No `pip`/`venv`/`poetry`.
- **Type checking:** `ty` in strict mode = the rules raised to `error` under `[tool.ty.rules]` in `pyproject.toml` (ty has no `--strict` flag). Every function is typed; no `Any` leaks at boundaries.
- **Tests:** `pytest` + `pytest-asyncio` (HA style). **100% unit coverage required** — no new code without tests.
- **Lint/format:** `ruff` (`uv run ruff check .` and `ruff format --check .`).
- **Audit:** `uv run pip-audit` in CI. Five advisories are ignored there: four orjson advisories (`PYSEC-2026-4403/4404/4405/4406`) and Pillow `CVE-2026-137940` (GHSA-rr9w-vmjp-9cg9). orjson 3.13.0 is the newest release and every version ≤ 3.13.0 carries the four advisories — unpatched upstream (Trail of Bits, 2026-12-10); Pillow 13.0.0 is likewise the newest release and every version ≤ 13.0.0 is affected. Both arrive only through the HA test harness, so there is nothing to upgrade to. Drop the ignores once fixed releases ship.
- **HA tooling:** `hassfest` and the HACS action (`hacs/action` in `validate.yml`, the catalog's own checks) must pass, without `ignore`. Follow HA developer docs: https://developers.home-assistant.io/
- **HA API facts (2026.10+):** config-flow schemas use `probatio`, not `voluptuous`; `async_setup_entry` returns `bool`; the test harness `pytest-homeassistant` versions track HA releases — its version must match the HA release tests run against (currently 2026.12.2, which the integration itself targets; the old `pytest-homeassistant-custom-component` is broken and retired, do not reinstall it).

## Code conventions

- Async-first; HA integration code runs in HA's event loop. Never block it (no sync I/O, no `time.sleep`). When touching `async_setup_entry` or anything it calls synchronously (helpers, constructors, module-level work that runs per call), check the path for blocking calls — e.g. `ZoneInfo(...)` (reads the tz database from disk; build zones only once as module-level constants, `const.HELSINKI`), `open()`, `os.stat`, `requests`.
- Use one `DataUpdateCoordinator` per config entry, shared by all sensors, as the single publisher of results; nothing polls on a timer — the refresh triggers are in `ARCHITECTURE.md` §8.
- All external HTTP via `hass.helpers.aiohttp_client.async_get_clientsession(hass)`.
- Config via `config_flow.py` (UI). Validate in the flow; `async_setup_entry` trusts the stored entry.
- State lives in `entry.runtime_data`; persist only what must survive restart (the price cache and the daily sums, both via `Store`).
- Type everything: config entries, coordinator data, dataclasses for rows (timestamp, price, kWh).
- Efficient math: O(1) per folded interval, O(days) per refresh over the ≤ ~400 retained day records. No re-reading of full history on a refresh. Raspberry-Pi efficiency is a hard constraint.
- Timezone: `Europe/Helsinki`. Billing period = calendar month, reset on the 1st. Handle DST explicitly.
- Terminology: **Home Assistant Marketplace**, not HACS — HACS is the old name of the same store, so docs, README, translations and PR text say *Marketplace*. The release asset keeps its `hacs.json` filename; that is the file format the Marketplace reads.
- Markdown docs (`README.md`, `docs/`, `ARCHITECTURE.md`): write a multi-term formula with GitHub's math extension — `$...$` inline and `$$...$$` blocks in KaTeX/MathJax syntax (`\frac`, `\sum`, `\begin{aligned}`, `\text{}`), not ASCII formulas or `text` code blocks. A one-line relation (`a = b + c`) may stay a code span. Code spans stay for what is literal: entity ids, attribute names, units and YAML.

## Layout — see `ARCHITECTURE.md` §3 for responsibilities

```text
custom_components/kulutusvaikutus/
  __init__.py      # async_setup_entry / async_unload_entry
  manifest.json    # hassfest-compliant
  config_flow.py   # UI setup + options
  const.py         # periods, units, keys
  coordinator.py   # refresh triggers, interval folding, results
  prices.py        # sahkotin.fi client + backoff/cache
  calculation.py   # pure kulutusvaikutus math (no HA deps)
  sensor.py        # all SensorEntities
  binary_sensor.py   # cheap-electricity boolean (see ARCHITECTURE.md)
tests/
  conftest.py          # fixtures + the CSV loaders
  fixtures/            # real bill validation triplets
  test_calculation.py  # pure math + CSV validation fixtures
  test_prices.py       # sahkotin.fi client, backoff
  test_coordinator.py  # triggers, interval folding, restart
  test_sensor.py       # all entities (sensors and the binary sensor)
  test_config_flow.py  # UI flows
  test_init.py         # setup, unload, migration
  test_translations.py # strings.json vs every locale
.github/workflows/ci.yml         # tests, audit, lint, type check, hassfest
.github/workflows/validate.yml   # hacs/action, the checks the catalog review runs
```

`calculation.py` has **no HA imports** so it is unit-testable without a running HA.

## Common commands

```bash
uv sync
uv run pytest  # coverage gate and report are in pyproject's addopts
uv run ruff check . && uv run ruff format --check .
uv run ty check
uv run pip-audit --ignore-vuln PYSEC-2026-4403 --ignore-vuln PYSEC-2026-4404 --ignore-vuln PYSEC-2026-4405 --ignore-vuln PYSEC-2026-4406 --ignore-vuln CVE-2026-137940
python3 -m script.hassfest  # inside HA dev checkout, or via hassfest action
# local, without an HA checkout (SELinux hosts need label=disable; a plain bind mount is denied):
docker run --rm --security-opt label=disable -v "$PWD:/github/workspace" ghcr.io/home-assistant/hassfest
```

## Testing rules

- Unit tests must cover every branch (100% coverage gate).
- **Validation tests use real data:** one triplet per billing month in `tests/fixtures/` — `realdata-<YYYY-MM>.csv` (hourly consumption, Datahub export: `Start Time;Quantity`, decimal comma), `realdata-<YYYY-MM>.prices.csv` (`timestamp,price` in €/kWh, provenance of real prices in the expected file) and `realdata-<YYYY-MM>.expected.json` (the bill's `kwh`, the month's `intervals` — 745 in a month with a fall-back day — `simple_average`, `weighted_average`, `effect`). `test_calculation.py` picks every `*.expected.json` up automatically; a missing prices file skips only the price test. Do not replace real-data tests with synthetic-only ones.
- HA tests use the `hass` fixture from `pytest-homeassistant`; custom integrations are enabled there by default, no wrapper fixture needed. Drive the coordinator like production does: patch `homeassistant.util.dt.utcnow`, publish the consumption sensor's state and refresh (helpers `poll()` / `make_coordinator()` / `FakeSource` in `tests/test_coordinator.py`); mock sahkotin.fi with `aioclient_mock` (first registration wins; recent dates, the client trims prices older than 60 days). The `Store` works in memory within a test but HA's delayed save never fires under `async_fire_time_changed`: call `coordinator.async_flush()` to persist before a cold-start check. HA's own setup-retry never completes in the harness: test `ConfigEntryNotReady` by removing and re-adding the entry.
- Mock `aiohttp` and HA `Store`; test backoff timings with a fake clock, not real sleeps.
- Test DST boundaries (March/October), month rollover, 15-min and hourly resolution, empty/zero-consumption windows.
- The 24 h soak test on a Raspberry Pi is still outstanding.

## CI / release

- GitHub Actions on every push/PR: tests → audit → lint → type check → hassfest, plus the HACS action (`validate.yml`, also nightly). The test job uploads `coverage.xml` to Coveralls (`coverallsapp/github-action`, the workflow token as the repo token, no secret; `base-path` maps the XML's bare filenames onto the repository), which feeds the dynamic coverage badge in `README.md`; the release gate skips the upload.
- Dependabot (`.github/dependabot.yml`) opens weekly PRs for pinned Actions and for the uv dev toolchain (HA test harness grouped separately from lint/type tooling); CI gates them like any PR.
- **Every change lands as a pull request into `main`; do not push commits straight to `main`.** Branch from `main`, push the branch, `gh pr create`, wait for green CI, then squash-merge. GitHub's automatic release notes list exactly the pull requests merged since the previous tag, so a direct commit would be invisible in them.
- The **PR title is the release-note line**: write it as an imperative summary ("Add a current-day sensor"), not "Fixed stuff". Label the PR `enhancement`, `bug`, `documentation` or `dependencies` so `.github/release.yml` groups it; an unlabelled PR falls into "Other".
- The **PR body carries the closing keyword** — `Fixes #<n>`, one per line for several issues — so the squash-merge closes each issue and links it to the release. Never close an issue by hand when the PR that fixes it lacks the keyword; edit the PR body instead. `gh pr merge --squash` keeps the body's keywords in the commit message.
- **Never publish a release or push a version tag unless the maintainer asks for it in the current request.** Opening and merging pull requests is fine; tagging, `gh release create`, re-uploading release assets and similar release actions need an explicit ask each time.
- Release (only on request): bump `version` in **both** `custom_components/kulutusvaikutus/manifest.json` (the one the tag is checked against and the Marketplace reads) and `pyproject.toml` (PEP 621 requires `project.version`; keeping the two in step stops them drifting), run `uv lock` (the lockfile records the project version, and CI's `uv sync --locked` fails without it), merge, push a tag `v<version>`. `.github/workflows/release.yml` re-runs the CI gate (as a reusable workflow), refuses a tag that does not match the manifest, zips `custom_components/kulutusvaikutus` (the release asset named in `hacs.json`) and publishes the GitHub release with GitHub's automatically generated notes (`.github/release.yml` groups the merged pull requests by label; the notes never include direct commits, which is why every change goes through a PR). MIT licensed.
- Never merge with red CI or <100% coverage.

## Guardrails

- Do not add dependencies lightly: prefer HA built-ins and stdlib. Justify any new dep.
- Do not change the public sensor names/units without a migration note.
- When a piece of functionality is removed, delete it completely: no dead code, branches, config keys, translation strings, tests or docs may mention it afterwards (`grep -rni` the feature's name across `custom_components/`, `tests/`, `README.md` and `ARCHITECTURE.md`), and revise the matching `ARCHITECTURE.md` §11 decision instead of leaving the old one standing.
- Do not do file or network I/O in `calculation.py`.
- When a requirement in the summary above is ambiguous, implement the confirmed decision from `ARCHITECTURE.md` §11 (or the simplest HA-idiomatic option if none applies), and note the assumption in the PR.
