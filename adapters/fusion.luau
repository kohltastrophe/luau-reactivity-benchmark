--!strict

local Types = require("./types")
-- Require submodules directly because the package root loads RobloxExternal, which requires `game`.
local FusionTypes = require("@fusion/Types")
local External = require("@fusion/External")
local Value = require("@fusion/State/Value")
local Computed = require("@fusion/State/Computed")
local Observer = require("@fusion/Graph/Observer")
local peek = require("@fusion/State/peek")
local scoped = require("@fusion/Memory/scoped")
local doCleanup = require("@fusion/Memory/doCleanup")

-- Fusion aborts invalidation walks after ~1s assuming a cycle. Deep lattices revisit nodes
-- enough times to trip that timer, so relax it to let acyclic graphs run to completion.
External.safetyTimerMultiplier = 1e9

-- Synchronous scheduler stub. Non-fatal errors throw so broken bench bodies fail the run.
local provider: FusionTypes.ExternalProvider = {
	policies = { allowWebLinks = false },
	logErrorNonFatal = function(errorString: string): ()
		error(errorString, 0)
	end,
	logWarn = function(_errorString: string) end,
	doTaskImmediate = function(resume: () -> ())
		resume()
	end,
	doTaskDeferred = function(resume: () -> ())
		resume()
	end,
	startScheduler = function() end,
	stopScheduler = function() end,
}
External.setExternalProvider(provider)

type ComputedNode = Types.Computed
type Signal = Types.Signal
type Framework = Types.Framework

local scope: FusionTypes.Scope<{}>? = nil
local currentUse: ((FusionTypes.StateObject<any>) -> any)? = nil

local function getScope(): FusionTypes.Scope<{}>
	local s = scope
	if s then
		return s
	end
	local created = scoped()
	scope = created
	return created
end

local function readState(node: FusionTypes.StateObject<any>): any
	if currentUse then
		return currentUse(node)
	end
	return peek(node)
end

-- Run a callback with `currentUse` bound so `node.read()` subscribes through Fusion's `use`.
local function runWithUse(use: FusionTypes.Use, fn: () -> ...any): any
	local prev = currentUse
	currentUse = use
	local res = fn()
	currentUse = prev
	return res
end

local function cleanup() -- Fusion errors on cleaning a scope twice
	currentUse = nil
	local s = scope
	scope = nil
	if s then
		doCleanup(s)
	end
end

local M: Framework = {
	signal = function(initial: any): Signal
		local node = Value(getScope(), initial)
		return {
			read = function()
				return readState(node)
			end,
			write = function(v: any)
				node:set(v)
			end,
		}
	end,
	computed = function(fn: () -> any): ComputedNode
		local node = Computed(getScope(), function(use: FusionTypes.Use): any
			return runWithUse(use, fn)
		end)
		return {
			read = function()
				return readState(node)
			end,
		}
	end,
	-- Fusion has no standalone effect primitive, so pair a Computed with an eager Observer.
	-- Returning an incrementing run count forces Fusion to treat each run as a new value.
	effect = function(fn: () -> ...any)
		local s = getScope()
		local runs = 0
		Observer(
			s,
			Computed(s, function(use: FusionTypes.Use)
				runWithUse(use, fn)
				runs += 1
				return runs
			end)
		)
	end,
	withBatch = function(fn: () -> ())
		fn()
	end,
	withBuild = function<T>(fn: () -> T): T
		if scope then
			cleanup()
		end
		currentUse = nil
		scope = scoped()
		local ok, res = pcall(fn)
		if not ok then
			cleanup()
			error(res, 0)
		end
		return res
	end,
	cleanup = cleanup,
}

return M
