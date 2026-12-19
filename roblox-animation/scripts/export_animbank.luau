--!strict
-- export_animbank.luau - write every clip of an AnimBank as a KeyframeSequence .rbxm,
-- ready to upload as an Open Cloud `Animation` asset (upload_animbank.py drives it).
--
--   lune run export_animbank.luau -- <AnimBank.luau> <AnimBuild.luau> <outDir>
--
-- WHY (2026-10-14, Chop for Eggs): the game built its clips at runtime and registered
-- them with KeyframeSequenceProvider:RegisterKeyframeSequence. Those ids are
-- session-local - fine in Studio, not a substitute for uploaded assets in a published
-- server - and the build shipped with no uploaded animation at all. This exports the
-- SAME sequences the game builds, through the game's own AnimBuild module (one copy of
-- the pose maths), so the upload cannot drift from what Studio showed.
--
-- AnimBank and AnimBuild must be plain modules with no require() (they are loaded with
-- luau.load so absolute paths work). Writes <outDir>/<Clip>.rbxm and <outDir>/sigs.json
-- ({ [clip] = AnimBuild.sig(clip) }) so the game can tell a stale upload from a fresh one.

local fs = require("@lune/fs")
local luau = require("@lune/luau")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")

local args = process.args
if #args < 3 then
	print("usage: lune run export_animbank.luau -- <AnimBank.luau> <AnimBuild.luau> <outDir>")
	process.exit(2)
end

local function load(path: string): any
	return luau.load(fs.readFile(path), { debugName = path })()
end

local bank = load(args[1])
local build = load(args[2])
local outDir = args[3]
if not fs.isDir(outDir) then
	fs.writeDir(outDir)
end

local rbx = { Instance = roblox.Instance, CFrame = roblox.CFrame, Enum = roblox.Enum }
local sigs = {}
local n = 0
for name, clip in bank do
	if type(clip) ~= "table" or type(clip.keys) ~= "table" then
		continue
	end
	local seq = build.sequence(rbx, name, clip)
	fs.writeFile(`{outDir}/{name}.rbxm`, roblox.serializeModel({ seq }))
	sigs[name] = build.sig(clip)
	n += 1
	print(`wrote {name}.rbxm ({#clip.keys} keys)`)
end
fs.writeFile(`{outDir}/sigs.json`, serde.encode("json", sigs, true))
print(`{n} clips -> {outDir}`)
if n == 0 then
	process.exit(1)
end
