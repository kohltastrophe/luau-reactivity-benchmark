<div align="right">
<a href="https://discord.gg/kohl"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/kohltastrophe/kohltastrophe/main/.github/img/link-discord-dark.svg"><img alt="Discord" src="https://raw.githubusercontent.com/kohltastrophe/kohltastrophe/main/.github/img/link-discord.svg"></picture></a>
</div>

# Luau Reactivity Benchmark

[![CI](https://img.shields.io/github/actions/workflow/status/kohltastrophe/luau-reactivity-benchmark/runner.yml?style=for-the-badge)](https://github.com/kohltastrophe/luau-reactivity-benchmark/actions/workflows/runner.yml) [![License](https://img.shields.io/github/license/kohltastrophe/luau-reactivity-benchmark?style=for-the-badge)](LICENSE.md)

A headless Luau port of [js-reactivity-benchmark](https://github.com/milomg/js-reactivity-benchmark) comparing [Flux](https://github.com/kohltastrophe/flux), [Vide](https://github.com/centau/vide), [Fusion](https://github.com/dphfox/Fusion), [Charm](https://github.com/littensy/charm), and [signals](https://github.com/Roblox/signals) across identical dependency graphs. Every library runs under `luau -O2` (matching Roblox production bytecode optimization) and renders to a full breakdown (`chart.svg`) and a compact summary card ([`chart-small.svg`](https://raw.githubusercontent.com/kohltastrophe/luau-reactivity-benchmark/assets/chart-small.svg)).

<a href="https://raw.githubusercontent.com/kohltastrophe/luau-reactivity-benchmark/assets/chart.svg"><img src="https://raw.githubusercontent.com/kohltastrophe/luau-reactivity-benchmark/assets/chart.svg" width="100%"/></a>

## Reading the chart

Every timed row normalizes bars to the fastest library on that workload (`1.0×`), so shorter bars are faster. Run-to-run noise is roughly `±10%` even across multiple passes, so treat narrower gaps as ties.

| Visual cue | What it means |
| :--- | :--- |
| **Overall geometric mean** | Equal-weight geometric mean across all `23` timed rows (`20` upstream graph and throughput cases plus `3` teardown & GC cases). Memory rows are excluded from the headline score. |
| **Faded bar (`>10×`)** | Capped at `10×` on the x-axis so slower bars do not squash the rest of the chart; the true multiple is labeled next to the bar. |
| **Hatched red `DNF`** | The library hit a resource limit (`timeout`, `stack overflow`, `table overflow`, or `out of memory`) before finishing. DNFs are charged the `8s` per-run deadline (`160 ms/iter` in `kairo`) in the overall geometric mean. |
| **`evals`** | Number of computed and effect bodies executed per pass. Higher counts on the same row usually reflect unbatched updates or non-glitch-free intermediate evaluations; they are reported for transparency rather than failed. |

**Keep scope in mind when picking a library.** This suite measures pure reactive graph overhead (signal writes, dependency tracking, propagation, teardown, and GC), not Roblox `Instance` creation, property assignment, or UI layout. In a real game, engine work often dominates small reactive graphs, while high-frequency state, large inventories, or deep derived trees feel the gaps shown here. Immediate-mode UI libraries like [Iris](https://github.com/SirMallard/Iris) and virtual-DOM renderers like [react-luau](https://github.com/Roblox/react-luau) use different execution models and belong in a component-tree benchmark instead.

## What each suite tests

Every adapter runs the same graph shapes, iteration counts, and seeded RNG (`sfc32` / `xmur3a`, ported bit-for-bit from upstream).

| Suite | Rows | What it models |
| :--- | :---: | :--- |
| **kairo** | 9 | Classic propagation edge cases: `avoidable` (unchanged derived values), `broad` (wide fan-out), `deep` (long chains), `diamond` (glitch-free convergence), `mux` (selective fan-in), `repeated` (duplicate reads), `triangle` (skewed DAGs), `unstable` (branch switching), and `mol` (`fib(16)` node work). |
| **cellx** | 2 | The [cellx](https://github.com/Riim/cellx) interlinked 4-property layer lattice at `1,000` and `2,500` layers, stressing deep, dense dependency graphs. |
| **dynamic** | 6 | Rectangular graphs (`10x5` up to `1000x12`, plus a `5x500` deep chain) mixing static and runtime-varying dependencies with eager and lazy leaf reads. |
| **sbench** | 3 | Raw throughput for creating `20,000` signals (`createSignals`) and creating or updating computations (`createComputations`, `updateSignals`) across fan-in/fan-out topologies (`0→1`, `1→1 … 1000→1`, `1→2 … 1→1000`). |
| **teardown & GC** | 3 | Disposal and garbage-collection cost across `20,000` `signal → computed → effect` units (`60,000` nodes), paired with untimed memory retention stats. |

### Teardown, GC, and memory

Because Luau exposes deterministic full collections (`collectgarbage("collect")`) and heap KB (`gcinfo()`), [`bench/benches/gc.luau`](bench/benches/gc.luau) measures lifecycle costs that V8 benchmarks cannot isolate cleanly.

Three timed rows separate disposal trade-offs by design. `gc/teardown` times `cleanup()` after a warm-up cycle, which charges eager subscription unlinking. `gc/collect` times one full GC pass reclaiming the disposed graph, which charges designs that leave graph cleanup to GC. `gc/live` times one full GC pass while the `60,000`-node graph stays alive, measuring per-cycle weak-table tracing overhead.

A separate untimed pass writes `bench/memory.json` for the **memory** section at the bottom of `chart.svg`, which stays out of the overall geometric mean. `node footprint` reports steady-state live bytes per node on a second build after pool warm-up (including benchmark and adapter closures, normalized to the leanest library). `build retained` records KB still held after the first build, `cleanup()`, and collection (one-time caches and pre-update build state). `steady retained` averages incremental KB retained across 10 more build/cleanup cycles, where `~0 KB` confirms no per-build leak.

## Running locally

Requires Python 3.11+, [`luau`](https://github.com/luau-lang/luau), and [`wally`](https://github.com/UpliftGames/wally) on `PATH`. The first run installs Wally packages and rewrites Roblox-style `require(...)` calls automatically.

```sh
python3 benchmark.py                          # full run -> bench/*.json, chart.svg, chart-small.svg
python3 benchmark.py --passes 3               # keep each row's fastest across 3 interleaved passes
python3 benchmark.py --filter flux vide       # quick comparison without overwriting repo files
python3 benchmark.py --verify                 # run all 41 correctness checks only
```

<details>
<summary>More CLI options and environment variables</summary>

```sh
python3 benchmark.py --flag=--codegen              # test native codegen instead of -O2 interpreter
python3 benchmark.py --filter signals vide --write # overwrite JSON and SVG outputs for a subset
python3 benchmark.py --cpu "AMD EPYC 7763"         # override the CPU subtitle (default: host CPU or BENCH_CPU)
python3 chart.py --flag=--codegen --cpu ""         # re-render SVGs from existing JSON (--cpu "" hides CPU)
```

- `BENCH_CAP`: per-process kill timeout in seconds (default `60`).
- `BENCH_CPU`: overrides host CPU detection when `--cpu` is not passed.
- `LUAU_VERSION`: labels the Luau release shown in the chart header.

</details>

## Methodology & fairness

Every `(adapter, bench)` pair runs in its own fresh `luau` process so heap fragmentation and GC debt never bleed across rows. Timed runs interleave frameworks on every benchmark row, rotate framework order on each pass, warm up per upstream's rules, and force a full GC pass right before starting the clock. All suites report the fastest repeat except `cellx`, which reports the mean across up to 10 fresh builds. A single run aborts as `timeout` after `8s`, and repeat loops stop early once timed work exceeds `10s` or wall time exceeds `30s`.

All adapters use each library's lowest-overhead reactive primitives with production flags and fail-fast error behavior:

| Adapter | Primitives & `{ read, write }` wiring | Production & parity settings |
| :--- | :--- | :--- |
| [`charm.luau`](adapters/charm.luau) | `signal`, `computed`, `effect`, `batch`, `effectScope`; direct `{ read, write }`, `effect` wrapper discarding truthy return values | Disables `flags.strict` and `flags.frozen` to match production builds; uses Charm's standard `batch` (which wraps each batch in `pcall`) |
| [`flux.luau`](adapters/flux.luau) | `createSignal`, `createMemo`, `createEffect`, `flush`, `scope`; direct `{ read, write }` and `effect` references | Hooks `Compat.setWarnHook` so effect errors caught during `flush()` re-throw after state reset, and guards `withBatch` against depth leaks on throw |
| [`fusion.luau`](adapters/fusion.luau) | `Value`, `Computed`, `Observer` + `Computed` (`effect`), `scoped` / `doCleanup`; closures forwarding active `use` (or `peek`) and `Value:set`, pass-through `withBatch` | Stubs a synchronous `ExternalProvider` (no `game`), throws `logErrorNonFatal`, and sets `safetyTimerMultiplier = 1e9` so deep acyclic lattices hit real VM limits instead of the ~1s loop guard |
| [`signals.luau`](adapters/signals.luau) | `createSignal`, `createComputed`, `createEffect`, `SignalsScheduler.batch`; read closures forwarding the active `Signals.scope`, direct `write`, per-build dispose list | Pins `SignalsSchedulerResetStateAfterErrors` to `false` (outside Roblox, its `DefineFastFlag` fallback defaults to `true` and wraps batches and effects in `xpcall` + `debug.traceback`) |
| [`vide.luau`](adapters/vide.luau) | `source`, `derive`, `effect`, `batch`, `root`; direct `{ read, write }` (`source` is both) and `effect` references | Requires core submodules directly (skipping the Roblox UI `init.luau`) and sets `flags.strict = false` |

Libraries with zero-arg getters and plain setters (`Charm`, `Flux`, `Vide`) pass their primitive functions directly into `{ read, write }`. Libraries with explicit tracking handles (`Fusion`, `signals`) wrap reads (and `Value:set` for `Fusion`) in thin forwarding closures for the active `use` or `scope` argument.

<details>
<summary>Correctness checks, pipeline stages, and differences from upstream</summary>

### Correctness checks (`--verify`)

`--verify` probes every adapter first, then runs `41` isolated checks per adapter (`40` suite checks plus `contract/lifecycle` in [`bench/main.luau`](bench/main.luau)). Unit and small-scale checks must pass as `"ok"`. The 8 full-scale lattice checks (`cellx` and the 6 timed `dynamic` configs) allow resource DNFs (`timeout`, `overflow`, `table-overflow`, `oom`) while failing on wrong values or runtime errors.

- `contract/lifecycle`: checks `withBuild` return forwarding, synchronous initial and batched effects, `nil` signal writes, idempotent `cleanup()`, and effect error propagation in `withBuild` and `withBatch`.
- `kairo`: runs upstream's value assertions across two passes to catch leaked state, plus initial effect execution and upstream's effect-count floors.
- `sbench`: checks `createSignals` (including `nil` writes) and verifies every create/update topology runs effects at least as often as a library that skips equal writes.
- `cellx`: verifies upstream's golden leaf values at `1,000` and `2,500` layers.
- `dynamic`: checks upstream's unit-test graphs and all 6 timed configs against golden leaf sums ([`bench/golden.ts`](bench/golden.ts) regenerates them).
- `gc`: checks that `cleanup()` disposes built effects so later writes never re-run them, and validates `gc/memory` stats.

Value-producing timed runs (`kairo`, `cellx`, and `dynamic`) also check their outputs on every repeat. If any timed row finishes `wrong` or `error`, `benchmark.py` prints a failure report, leaves existing JSON and SVG files untouched, and exits non-zero. Across multi-pass runs, `wrong` and `error` verdicts stay sticky so a fast broken pass cannot hide a failure.

### Pipeline stages

1. **Assemble** ([`assemble.py`](assemble.py)): runs `wally install` when `wally.toml`, `wally.lock`, or `assemble.py` changes, rewrites Roblox instance `require(...)` chains and `Packages/_Index` shims to Luau string requires, and writes `@<name>` aliases to `.luaurc`.
2. **Measure** ([`bench/main.luau`](bench/main.luau)): executes each `(adapter, bench)` pair in an isolated `luau` process through [`bench/harness.luau`](bench/harness.luau).
3. **Count**: records chart evaluation counts (`harness.count`) and memory snapshots in separate untimed processes while keeping upstream's own `kairo` and `dynamic` counters inline.
4. **Report** ([`benchmark.py`](benchmark.py), [`chart.py`](chart.py)): prints ranked tables, writes `bench/results.json` and `bench/memory.json`, and renders `chart.svg` and `chart-small.svg`.

### Differences from upstream

Iteration counts are scaled down for headless `luau` while keeping identical graph topologies: `kairo` runs `50` iterations per repeat (vs. `500`), `sbench` uses `20,000` create and `1,500` update base counts (vs. `100,000`), and `dynamic` runs `300–12,000` iterations (vs. `500–600,000`).

`sbench/createSignals` passes `scount = 0` into a preallocated `COUNT`-element table instead of creating `COUNT` untimed setup signals first, so scope-owning libraries (`Fusion`) are not charged `2×` disposal inside `cleanup()`. Upstream's `map` and `reduce` bodies use plain Luau loops with identical read order, and wrong leaf values fail the run instead of only logging.

</details>

## Adding a framework

Add `adapters/<name>.luau` (or `adapters/<name>/init.luau`) returning the [`Types.Framework`](adapters/types.luau) contract, and optionally register a lazy loader in [`bench/main.luau`](bench/main.luau) for static typechecking:

- **Wally package**: add it under `[dependencies]` in [`wally.toml`](wally.toml) matching the adapter name and import it via `require("@<name>")`. Use `@<name>/sub/module` to skip a Roblox-only root module, or `@<name>.<Child>` for Rojo monorepo mounts.
- **Local source**: `require` the module by relative path.

Adapters must create reactive nodes inside `withBuild`, forward `withBuild`'s return value, run effects synchronously before `withBuild` and outermost `withBatch` return, accept `nil` signal writes, propagate errors thrown inside effects, and make `cleanup()` idempotent so disposed effects never re-run. Verify the adapter and test suite before running full passes:

```sh
python3 benchmark.py --verify --filter <name>
python3 benchmark.py --filter <name>
python3 -m unittest discover -s tests -v
```

## Acknowledgments

Ported from [milomg/js-reactivity-benchmark](https://github.com/milomg/js-reactivity-benchmark), which builds on the [cellx](https://github.com/Riim/cellx), [Reactively](https://github.com/milomg/reactively), and [SolidJS](https://github.com/solidjs/solid) benchmarks.

## Sponsors

If this benchmark or my Luau libraries are useful to you or your team, you can support ongoing maintenance through [GitHub Sponsors](https://github.com/sponsors/kohltastrophe) or [Ko-fi](https://ko-fi.com/kohltastrophe).

<p align="center">
  <a href="https://github.com/sponsors/kohltastrophe"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/kohltastrophe/kohltastrophe/badges/sponsor-github-dark.svg" /><img src="https://raw.githubusercontent.com/kohltastrophe/kohltastrophe/badges/sponsor-github-light.svg" alt="GitHub Sponsors" width="390" /></picture></a><a href="https://ko-fi.com/kohltastrophe"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/kohltastrophe/kohltastrophe/badges/sponsor-kofi-dark.svg" /><img src="https://raw.githubusercontent.com/kohltastrophe/kohltastrophe/badges/sponsor-kofi-light.svg" alt="Ko-fi" width="390" /></picture></a>
</p>

<p align="center">
  <a href="https://kohltastrophe.github.io/kohltastrophe/sponsors.svg"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/kohltastrophe/kohltastrophe/badges/sponsors-dark.svg" /><img src="https://raw.githubusercontent.com/kohltastrophe/kohltastrophe/badges/sponsors-light.svg" alt="Sponsors" /></picture></a>
</p>
