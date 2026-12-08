--!strict

--[[
The adapter interface, milomg/js-reactivity-benchmark's `ReactiveFramework`:

	signal(initial) -> { read, write }   a writable source; write(nil) stores and propagates nil
	computed(fn)    -> { read }          a memoized derivation; fn reads via node.read()
	effect(fn)                           a reaction; re-runs when its reads change
	withBatch(fn)                        run fn and flush effects synchronously before returning
	withBuild(fn)   -> T                 run fn inside an owner/root, flush initial effects synchronously, return fn's result
	cleanup()                            dispose everything the last withBuild created (idempotent)

Contract invariants (enforced by `contract/lifecycle` in `bench/main.luau`):
- All signals, computeds, and effects are created inside `withBuild`.
- Every `withBuild` is followed by `cleanup()` before the next one.
- Effects run synchronously during `withBuild` and flush synchronously before outermost `withBatch` returns.
- Errors thrown inside effects during `withBuild` or `withBatch` must propagate rather than being swallowed.
]]

export type Computed = {
	read: () -> any,
}

export type Signal = {
	read: () -> any,
	write: (any) -> ...any,
}

export type Framework = {
	signal: (initial: any) -> Signal,
	computed: (fn: () -> any) -> Computed,
	effect: (fn: () -> ...any) -> (),
	withBatch: (fn: () -> ()) -> (),
	withBuild: <T>(fn: () -> T) -> T,
	cleanup: () -> (),
}

export type Case = {
	name: string,
	per: number?,
	run: (bridge: Framework) -> number,
	evals: ((bridge: Framework) -> number)?,
}

export type Check = {
	name: string,
	scale: boolean?,
	run: (bridge: Framework) -> (),
}

export type Suite = {
	cases: { Case },
	checks: { Check },
}

return {}
