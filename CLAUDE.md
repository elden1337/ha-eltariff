# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Local Workspace

Always check `LOCAL_WORKSPACE.md` for local development notes, setup quirks, and environment-specific information. This file is gitignored and may contain frequently changing local configuration — always read it before starting work.

## Specialist agents

Four Claude Code agents (`.claude/agents/*.md`; their full definitions live in `agents/<name>/AGENT.md`). Two are read-only reviewers, two write within a restricted scope.

| Agent | Role | Invoke when |
|---|---|---|
| `test-writer` | Writes tests only, under `tests/` | **At the start** of any task that will need tests: new behavior, bug fix, changed billing/schedule/model semantics. Pass it the spec, not the implementation. |
| `ha-specialist` | Read-only reviewer | Home Assistant lifecycle, entities, platforms, `config_flow.py`, `coordinator.py`, storage/restore behavior, diagnostics, or `manifest.json` |
| `elmarknad-specialist` | Read-only reviewer | DSO tariff interpretation, price components, billing and peak calculations, VAT treatment, schedule resolution, or tariff/time-period boundaries |
| `documenter` | Edits Markdown docs and agent definitions only | **Last** in every cycle that changed behavior, architecture, commands, tests layout, or the agent roster. Skip only for purely mechanical edits with no doc impact. |

### Work cycle

1. **Spec** — pin down the expected behavior (consult the specialists on design if the area calls for it).
2. **`test-writer`** — blind tests from the spec. They may fail; that is expected (TDD).
3. **Implement** until the new tests and the full suite pass and ruff is clean. If a test looks wrong against the spec, resolve that explicitly rather than weakening it.
4. **Specialist review** — `ha-specialist` / `elmarknad-specialist` on the diff when it touches their areas.
5. **`documenter`** — checks README, CLAUDE.md, CONTRIBUTING.md and agent docs against the diff and updates them.

Give each agent the question or diff and the pertinent project context. Specialists are advisors, not implementers. Address a `REVISE` or `REJECT` verdict before finalizing, or explain why you are overriding it. Treat tariff rules as DSO-specific: verify them against the available contract or API data rather than assuming one Swedish billing rule applies universally.

The write scopes of `test-writer` (`tests/`) and `documenter` (`*.md`, `agents/`, `.claude/agents/`) are enforced by a `PreToolUse` hook (`.claude/hooks/restrict-writes.py`) declared in each agent's frontmatter.

## Commands

```bash
# Run all tests
.venv/bin/python -m pytest tests/

# Run a single test file
.venv/bin/python -m pytest tests/test_billing.py -v

# Run a single test
.venv/bin/python -m pytest tests/test_billing.py::TestPeakTrackerCapacity::test_at_capacity_higher_than_min_replaces -v

# Lint
.venv/bin/ruff check custom_components/ tests/

# Lint + auto-fix
.venv/bin/ruff check --fix custom_components/ tests/
```

## Architecture

This is a Home Assistant custom integration (`custom_components/eltariff/`) that fetches Swedish DSO grid tariff data from a REST API and exposes it as HA sensors.

### Data flow

```
API (REST) → TariffApiClient → TariffCollection (cached)
                                      ↓
                            EltariffCoordinator (DataUpdateCoordinator)
                              - polls /info every ~12h (with jitter)
                              - fetches /tariffs only when tariffDataLastUpdated changes
                              - recomputes ActiveTariffSnapshot every 60s from cached data
                                      ↓
                            EltariffCoordinatorData
                              .snapshot   → sensors read this
                              .collection → used for schedule resolution
                              .next_transition → NextTransitionSensor
                              .price_curves → PriceCurveSensor, overlaid onto the snapshot
                              .fetched_at → real wall-clock time of the update
```

### API models (`api/models/`)

All API models are frozen dataclasses with `from_dict(d)` class methods — **no mutable state, no HA dependencies**. This makes them fully unit-testable without any HA fixtures. Key types:

- `Tariff` — top-level tariff with `valid_period`, `fixed_price`, `energy_price`, `power_price` (each a `PriceGroup`)
- `PriceComponent` — a single price component with a `Price` value object (`price_ex_vat`, `price_inc_vat`, `currency`)
- `ActiveTariffSnapshot` — the resolved view of which components are active right now; this is what sensors consume
- `ValidPeriod` — value object with `from_including: date` and `to_excluding: date | None`

### Billing layer (`billing/`)

Stateful, but also HA-free and fully unit-testable. Three modules:

- `iso_duration.py` — pure functions: `parse_iso_duration`, `period_start`, `period_end`, `is_same_period`. All period boundaries are calendar-aligned (P1M → first of month, P3M → quarters, P1Y → Jan 1).
- `peak_tracker.py` — `PeakTracker` keeps the top-N peaks across a peak reset period (one peak per selection period). `observed_peak` = min of stored peaks (the floor the customer has already committed to). `charged_peak` is derived via `peak_function` (average/maximum/minimum).
- `cost_service.py` — `CostService` orchestrates everything. Fed energy readings via `on_energy_update`; queried via `get_breakdown`. Peak resets use `peakResetPeriod` independently of billing costs; older API data falls back to `billingPeriod`. Fixed costs are returned as a lump sum for the billing period (annual/N, where N depends on billing period length) — not prorated mid-period.

### Price curves and tariff shape

- Components with a `url` are dynamic: `/tariffs` gives them a `null` price (parsed as 0 until overlaid). The coordinator fetches `PricesResponse` from the component's own `url` (e.g. `/prices?product=...`, falling back to `/prices?componentId=...`) for today and tomorrow, and `price_curve_helpers.overlay_prices_on_snapshot` writes the current entry into the snapshot. Future prices may arrive as `forecast` or `preview`; only `start`, `end` and `priceExVat` are required (inc-VAT is derived at 25% when missing); the unit comes from the response (`PricesResponse.price_unit`).
- The "Energy price total" sensor sums energy components plus power-group components that have a `url` (`ActiveTariffSnapshot.curve_power_components`, `total_price_with_curves_{inc,ex}_vat`); static banded power is excluded. It sums at full precision and rounds once. `CostService` also bills these power-group curve components per consumed kWh into `price_curve_cost` (`_energy_rates` + `curve_power_components`), and `CostService._peak_component` skips `url` components so they are never charged as a peak. Assumption: the API labels e.g. Göteborg Energi Nät's hourly "timpris" as unit kW, but it is deliberately treated as per-kWh; the `url` check is a structural proxy and ignores the unit. Not retroactive: `peak_cost` already accrued for such a component mid-period is not migrated.
- `tariff_shape.py` answers structural questions (banded power, `main`/`tax` energy references, fixed price). The sensor and binary_sensor platforms use it to decide which entities to create, and remove registry entries the tariff no longer provides.
- A tariff whose `valid_period` starts in the future is resolved at its start date so sensors are not unknown; `EltariffCoordinatorData.fetched_at` holds the real current time, which price-curve sensors use instead of `snapshot.at`.

### Time zones

Tariff schedules are wall-clock times in the tariff's timezone (`Tariff.time_zone`, falling back to `ServerInfo.timezone`; exposed as `coordinator.local_tz`). `resolve_active_components` and `next_transition_at` match against the datetime as given, so **never pass them UTC**: every band would shift by 1h in winter and 2h in summer. `CostService(tz=...)` converts all incoming timestamps itself, so callers may pass UTC. Compare period boundaries with `is_same_period`, not `==`: datetimes sharing a tzinfo compare by wall clock and ignore `fold`, which merges the repeated hour when DST ends. For "today", use `datetime.now(tz=...)`, not `date.today()`.

### Async and HA integration

The coordinator and sensors are async HA components. `CostService` and `PeakTracker` are synchronous — they are called from within the async sensor property accessors, which is fine since they do no I/O. `CostService` state is persisted via `homeassistant.helpers.storage.Store` (loaded in `async_setup_entry` before the sensor platforms are set up, debounced saves on energy updates, flushed on unload/shutdown). The cost sensors' `RestoreEntity` `cost_service_state` attribute remains as a legacy fallback when the Store is empty.

### Config flow

Two-step setup: (1) select DSO from `KNOWN_DSOS`, (2) select tariff (labels include validity period to disambiguate same-name tariffs). Options flow allows reconfiguring VAT mode, bearer token, and energy sensor without re-setup. If a tariff ID expires, the coordinator auto-switches to the latest tariff with the same name.

### VAT mode

`"inc_vat"` / `"ex_vat"` is threaded through `CostService` via `vat_mode` property and applied at every price read. No price values are stored pre-VAT-adjusted.

### Testing

Tests live in `tests/`. The split is intentional:
- `test_models_unit.py` — all API model dataclasses, no fixtures needed
- `test_billing.py` / `test_billing_advanced.py` / `test_billing_time_of_use_peaks.py` — `PeakTracker` and `CostService`, including P1D peak replacement logic
- `test_iso_duration.py` — ISO duration and calendar-aligned period helpers
- `test_schedule.py` / `test_schedule_advanced.py` — schedule resolution (active period matching, calendar patterns)
- `test_local_time.py` — local-time behavior: band boundaries, DST days, local billing calendar, restoring UTC-saved state
- `test_price_curves.py` — `PricesResponse` parsing, price curve overlay, client URL handling
- `test_billing_power_curve.py` — power-group price-curve components billed per kWh, not as a peak
- `test_eon.py` — E.ON: open endpoint, and parsing of its response quirks (`{}` for unused objects, `/info` field names)
- `test_tariff_shape.py` — tariff-shape helpers that gate entity creation
- `test_energy_price_total_sensor.py` — "Energy price total" sensor: energy plus power-group price-curve components, single rounding, `components` attribute
- `test_models.py` — integration smoke tests against real sample JSON (skipped if `samples/` not populated; run `scripts/dump_tariff.py` first)

`asyncio_mode = "auto"` is set globally in `pyproject.toml`, so async test functions work without decorators.
