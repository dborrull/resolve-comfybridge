-- ComfyBridge probe, Workspace > Scripts > Comp (Lua). Checks the "script" route in Resolve Free.
-- Open a Fusion comp with a MediaIn, run it from Workspace > Scripts > Comp. Log: %TEMP%\comfybridge_probe\probe_lua.log
local SEP = package.config:sub(1, 1)
local dir = (os.getenv("TEMP") or "/tmp") .. SEP .. "comfybridge_probe"
os.execute(SEP == "\\" and ('if not exist "' .. dir .. '" mkdir "' .. dir .. '"') or ('mkdir -p "' .. dir .. '"'))
local L = {}
local function log(s) L[#L + 1] = tostring(s); print("[CB probe lua] " .. tostring(s)) end
local function try(label, fn)
    local ok, r = pcall(fn)
    log(string.format("%-26s %s", label, ok and tostring(r) or ("ERROR " .. tostring(r))))
    return ok, r
end

log("==== script probe (Lua) " .. os.date())
try("comp", function() return tostring(comp) end)
try("fusion", function() return tostring(fusion) end)
try("fusion.Version", function() return tostring(fusion.Version) end)
try("resolve (Resolve())", function() return tostring(Resolve and Resolve()) end)
try("app:GetVersionString", function() local r = Resolve and Resolve(); return r and r:GetVersionString() or "n/a" end)
try("project colour science", function()
    local r = Resolve(); local p = r:GetProjectManager():GetCurrentProject()
    local keys = {"colorScienceMode", "colorSpaceTimeline", "colorSpaceOutput", "colorSpaceInput",
                  "timelineWorkingLuminanceMode", "colorSpaceInputGamma", "colorSpaceTimelineGamma",
                  "colorSpaceOutputGamma", "useColorSpaceAwareGradingToolsV2", "isAutoColorManage"}
    local out = {}
    for _, k in ipairs(keys) do out[#out + 1] = k .. "=" .. tostring(p:GetSetting(k)) end
    return table.concat(out, "  ")
end)
try("comp attrs", function()
    local a = comp:GetAttrs()
    return "name=" .. tostring(a.COMPS_Name) .. " range=" .. tostring(a.COMPN_RenderStart) .. "-" .. tostring(a.COMPN_RenderEnd)
end)
try("tool list", function()
    local t = {}
    for _, tool in pairs(comp:GetToolList(false)) do t[#t + 1] = tool:GetAttrs().TOOLS_RegID .. ":" .. tool.Name end
    return table.concat(t, ", ")
end)
try("OCIO / CST / ACES tools", function()
    local regs = {"OCIOColorSpace", "OCIODisplay", "OCIOFileTransform", "GamutConvert", "ColorSpaceTransform", "FileLUT", "ACESTransform"}
    local out = {}
    comp:Lock()
    for _, id in ipairs(regs) do
        local t = comp:AddTool(id, -32768, -32768)
        out[#out + 1] = id .. "=" .. (t and "yes" or "no")
        if t then t:Delete() end
    end
    comp:Unlock()
    return table.concat(out, " ")
end)
local exr = dir .. SEP .. "script_render.0000.exr"
try("Saver render (comp:Render)", function()
    local src
    for _, tool in pairs(comp:GetToolList(false, "MediaIn")) do src = tool break end
    if not src then return "no MediaIn in comp" end
    comp:Lock()
    local sv = comp:AddTool("Saver", -32768, -32768)
    sv.Clip = exr
    sv.Input = src.Output
    pcall(function() sv.OpenEXRFormat.Depth = 2 end)  -- float
    comp:Unlock()
    local t = comp:GetAttrs().COMPN_CurrentTime
    local ok = comp:Render({Start = t, End = t, Tool = sv, Wait = true})
    sv:Delete()
    return "Render returned " .. tostring(ok)
end)
try("rendered file", function()
    for f in io.popen('dir /b "' .. dir .. '"'):lines() do if f:match("^script_render") then return f end end
    return "no file"
end)
try("Loader create", function()
    local ld = comp:AddTool("Loader", -32768, -32768)
    if not ld then return "AddTool Loader failed" end
    ld.Clip = exr
    local r = tostring(ld:GetAttrs().TOOLST_Clip_Name and ld:GetAttrs().TOOLST_Clip_Name[1])
    ld:Delete()
    return r
end)
try("python from io.popen", function()
    local h = io.popen("python --version 2>&1"); local s = h:read("*a"); h:close(); return s
end)

local f = io.open(dir .. SEP .. "probe_lua.log", "w")
if f then f:write(table.concat(L, "\n"), "\n"); f:close() end
log("log: " .. dir .. SEP .. "probe_lua.log")
