--!strict
-- WeaponPath - numbers-first check of a clip that swings a held weapon. DEV ONLY:
-- nothing requires it at runtime; it is driven from a Studio probe during play.
--
-- WHY (2026-10-12, Chop for Eggs). The first horizontal chop was signed off from
-- measured joint angles, never from where the AXE went, and it swept the axe behind
-- the player through the camera. A frame capture showed it, but a capture costs an
-- image per look. This answers the same questions in one line of text per frame:
-- where the weapon points, how high, whether it passes through the head or body,
-- and the biggest frame-to-frame jump (a snap).
--
--   local WP = require(ReplicatedStorage.Shared.Dev.WeaponPath)
--   local report = WP.sample(character, track, { step = 0.05 })
--
-- Frame convention: the character's ROOT. yaw 0 = straight ahead, +90 = the
-- character's left, -90 = its right, +-180 = behind (where the camera sits).

local RunService = game:GetService("RunService")

local WeaponPath = {}

export type Options = {
	step: number?, -- seconds between samples (default 1/30)
	from: number?, -- clip time to start at (default 0)
	to: number?, -- clip time to stop at (default track.Length)
	weapon: Model?, -- default: the character's HeldAxe
}

export type Row = {
	t: number,
	yaw: number, -- weapon direction, degrees
	pitch: number, -- weapon direction above horizontal, degrees
	headYaw: number, -- the weapon HEAD's position around the root, degrees
	headUp: number, -- weapon head height above the root, studs
	reach: number, -- weapon head distance from the root in the ground plane, studs
	clearHead: number, -- min distance from the weapon to the character's Head (negative = inside)
	clearBody: number, -- min distance to UpperTorso/LowerTorso (negative = inside)
}

local function boxDist(part: BasePart, p: Vector3): number
	local lp = part.CFrame:PointToObjectSpace(p)
	local h = part.Size / 2
	local q = Vector3.new(
		math.max(math.abs(lp.X) - h.X, 0),
		math.max(math.abs(lp.Y) - h.Y, 0),
		math.max(math.abs(lp.Z) - h.Z, 0)
	)
	if q.Magnitude > 0 then
		return q.Magnitude
	end
	return -math.min(h.X - math.abs(lp.X), h.Y - math.abs(lp.Y), h.Z - math.abs(lp.Z))
end

-- Sample points on the weapon: along the handle from just past the grip to its top,
-- plus the head's centre and eight corners.
local function weaponPoints(handle: BasePart, head: BasePart?, grip: Vector3): { Vector3 }
	local pts = {}
	local top = (handle.CFrame * CFrame.new(0, handle.Size.Y / 2, 0)).Position
	local axis = top - grip
	for i = 1, 8 do
		local f = 0.15 + 0.85 * i / 8
		table.insert(pts, grip + axis * f)
	end
	if head then
		table.insert(pts, head.Position)
		local h = head.Size / 2
		for _, sx in { -1, 1 } do
			for _, sy in { -1, 1 } do
				for _, sz in { -1, 1 } do
					table.insert(
						pts,
						(head.CFrame * CFrame.new(sx * h.X, sy * h.Y, sz * h.Z)).Position
					)
				end
			end
		end
	end
	return pts
end

local function settle()
	for _ = 1, 3 do
		RunService.RenderStepped:Wait()
	end
end

--- One row describing the weapon as it is posed right now.
function WeaponPath.measure(character: Model, weapon: Model?, t: number?): Row?
	local root = character:FindFirstChild("HumanoidRootPart") :: BasePart?
	local hand = character:FindFirstChild("RightHand") :: BasePart?
	local w = weapon or character:FindFirstChild("HeldAxe") :: Model?
	local handle = w and w:FindFirstChild("Handle", true) :: BasePart?
	local head = w and w:FindFirstChild("Head", true) :: BasePart?
	if not root or not hand or not handle then
		return nil
	end
	local rc = root.CFrame
	local dir = rc:VectorToObjectSpace(handle.CFrame.UpVector)
	local hp = rc:PointToObjectSpace(if head then head.Position else handle.Position)
	local clearHead, clearBody = math.huge, math.huge
	local headPart = character:FindFirstChild("Head") :: BasePart?
	local body = {
		character:FindFirstChild("UpperTorso") :: BasePart?,
		character:FindFirstChild("LowerTorso") :: BasePart?,
	}
	for _, p in weaponPoints(handle, head, hand.Position) do
		if headPart then
			clearHead = math.min(clearHead, boxDist(headPart, p))
		end
		for _, b in body do
			if b then
				clearBody = math.min(clearBody, boxDist(b, p))
			end
		end
	end
	return {
		t = t or 0,
		yaw = math.deg(math.atan2(-dir.X, -dir.Z)),
		pitch = math.deg(math.asin(math.clamp(dir.Y, -1, 1))),
		headYaw = math.deg(math.atan2(-hp.X, -hp.Z)),
		headUp = hp.Y,
		reach = Vector3.new(hp.X, 0, hp.Z).Magnitude,
		clearHead = clearHead,
		clearBody = clearBody,
	}
end

--- Freeze `track` at evenly spaced times and measure each. Returns rows, a summary,
--- and the rows formatted one per line for a probe to print.
function WeaponPath.sample(character: Model, track: AnimationTrack, opts: Options?)
	local o = opts or {}
	-- A freshly loaded track reports Length 0 until its sequence has loaded, and a
	-- TimePosition clamped to 0 then measures whatever pose was there BEFORE it (seen
	-- 2026-10-12: a carry pose read as pointing forward because the previous probe's
	-- pose was measured). Wait for the real length first.
	local t0 = os.clock()
	while track.Length <= 0 and os.clock() - t0 < 3 do
		RunService.RenderStepped:Wait()
	end
	local step = o.step or 1 / 30
	local from = o.from or 0
	local to = o.to or track.Length
	local rows: { Row } = {}
	track:Play(0, 1, 0)
	local t = from
	while t <= to + 1e-6 do
		track.TimePosition = math.min(t, math.max(0, track.Length - 1e-3))
		settle()
		local r = WeaponPath.measure(character, o.weapon, t)
		if r then
			table.insert(rows, r)
		end
		t += step
	end
	track:Stop(0)
	return WeaponPath.summarise(rows)
end

--- Measure in REAL time while something else drives the animation (chains, fades).
function WeaponPath.record(character: Model, seconds: number, weapon: Model?)
	local rows: { Row } = {}
	local t0 = os.clock()
	while os.clock() - t0 < seconds do
		RunService.RenderStepped:Wait()
		local r = WeaponPath.measure(character, weapon, os.clock() - t0)
		if r then
			table.insert(rows, r)
		end
	end
	return WeaponPath.summarise(rows)
end

local function angleBetween(a: Row, b: Row): number
	local function v(r: Row): Vector3
		local y, p = math.rad(r.yaw), math.rad(r.pitch)
		return Vector3.new(-math.sin(y) * math.cos(p), math.sin(p), -math.cos(y) * math.cos(p))
	end
	return math.deg(math.acos(math.clamp(v(a):Dot(v(b)), -1, 1)))
end

function WeaponPath.summarise(rows: { Row })
	local s = {
		minClearHead = math.huge,
		minClearBody = math.huge,
		maxRight = 0, -- most negative yaw of the weapon head around the root
		maxLeft = 0,
		maxBehind = 0, -- largest |headYaw| (180 = straight behind, at the camera)
		maxStep = 0, -- largest change in weapon direction between consecutive rows, degrees
		maxStepAt = 0,
		lines = {} :: { string },
	}
	for i, r in rows do
		s.minClearHead = math.min(s.minClearHead, r.clearHead)
		s.minClearBody = math.min(s.minClearBody, r.clearBody)
		s.maxRight = math.min(s.maxRight, r.headYaw)
		s.maxLeft = math.max(s.maxLeft, r.headYaw)
		s.maxBehind = math.max(s.maxBehind, math.abs(r.headYaw))
		if i > 1 then
			local a = angleBetween(rows[i - 1], r)
			if a > s.maxStep then
				s.maxStep, s.maxStepAt = a, r.t
			end
		end
		table.insert(
			s.lines,
			string.format(
				"t=%.2f yaw=%4.0f pitch=%4.0f head@%4.0f up=%4.1f reach=%3.1f clrHead=%4.1f clrBody=%4.1f",
				r.t,
				r.yaw,
				r.pitch,
				r.headYaw,
				r.headUp,
				r.reach,
				r.clearHead,
				r.clearBody
			)
		)
	end
	return s
end

return WeaponPath
