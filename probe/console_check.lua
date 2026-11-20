-- Run from the Fusion Console (Lua):  dofile([[C:\Users\<user>\Documents\tools\DBS_ComfyBridge_Resolve\probe\console_check.lua]])
-- Forces the ComfyBridge Probe node to render, shows its trace, then runs the script probe.
local SEP = package.config:sub(1, 1)
local function p(...) print("[CB check]", ...) end

p("Fuses: path map ->", fusion:MapPath("Fuses:"))
p("UserData ->", fusion:MapPath("UserData:"))
local trace = (os.getenv("USERPROFILE") or "") .. SEP .. "comfybridge_probe_trace.txt"
local f = io.open(trace, "a")
p("io.open from console:", f and "ok" or "FAILED")
if f then f:write(os.date("%H:%M:%S "), "console_check start\n"); f:close() end

local tool = comp:FindTool("ComfyBridgeProbe1")
if not tool then
    for _, t in pairs(comp:GetToolList(false)) do
        if t:GetAttrs().TOOLS_RegID == "Fuse.ComfyBridgeProbe" then tool = t break end
    end
end
p("probe tool:", tool and tool.Name or "NOT FOUND")
if tool then
    local a = tool:GetAttrs()
    p("RegID:", a.TOOLS_RegID, " passthrough:", a.TOOLB_PassThrough)
    local t = comp.CurrentTime
    p("run probe value at", t, "=", tool.RunProbe[t])
    p("input connected:", tool.Input:GetConnectedOutput() and tool.Input:GetConnectedOutput():GetTool().Name or "nothing")
    p("forcing render of the probe (can take ~20 s)...")
    local ok, img = pcall(function() return tool.Output[t] end)
    p("render result:", ok, img)
end

local tf = io.open(trace, "r")
if tf then p("trace file:\n" .. tf:read("*a")); tf:close() else p("no trace file") end

local script = [[C:\Users\<user>\Documents\tools\DBS_ComfyBridge_Resolve\probe\ComfyBridge Probe (Lua).lua]]
p("running script probe:", script)
local ok, err = pcall(dofile, script)
if not ok then p("script probe error:", err) end
p("done. Logs in", (os.getenv("TEMP") or "") .. SEP .. "comfybridge_probe")
