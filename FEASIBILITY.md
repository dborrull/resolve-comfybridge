# ComfyBridge for DaVinci Resolve / Fusion: feasibility notes

## 0. Probe results (Resolve Free 20.3.2.9, 2026-11-20): measured, not assumed

| Check | Result |
|---|---|
| Fuse Lua runtime | LuaJIT 2.1.0-beta3, `ffi`, `io`, `os`, `bmd` available. `fusion` global = nil inside a Fuse. |
| Fusion Console (Lua) in Free | works (`io.popen`, `comp:FindTool`) |
| `io.popen` / `os.execute` from a Fuse | work. System Python 3.13.9, `py -3`, curl 8.22 are all found. |
| **Detached launch** (`start "" /B ...`) | returns at once, and the child process finishes on its own: **non-blocking runs are possible** |
| HTTP to ComfyUI 0.38.2 | works through both curl.exe and Python urllib |
| System Python modules | numpy, PIL yes. OpenEXR, PyOpenColorIO no. (Save EXR (ComfyBridge) already writes EXR with no dependencies, so its writer can be reused.) |
| **`Clip():PutFrame()` (write)** | **fails in Free**: returns false and writes no file, for EXR/PNG/JPG/TIF, any path form, any time. (Rembg-Fuse's write path probably needs Studio, or changed.) |
| `Clip():GetFrame()` (read) | **works** (read a float EXR written by OIIO) |
| **Raw float dump with ffi** (GetPixel loop → `float[]` → file) | **1080p RGBA float32 in ~0.05 s** each way (GetPixel / SetPixel loops are fast under LuaJIT). Verified with numpy: the plate is rebuilt exactly, rows bottom-to-top. |
| **`InImage:GetSource(t)`** (other frames from one Process call) | **works** (t−1, t+1, t+10): one button can send the whole range |
| Input image, non-managed project | float32, Rec.709, values −0.105…1.055 (codec over/undershoot), display-referred |
| **Image metadata** | Resolve tags the image: `ColorSpace` = primaries + white point (Rec.709 here), `GammaSpace` = {Gamma 2.4, LinearSlope 1, LinearLimit 0}, `Filename`. **The working space can be detected from this**; still to check what an RCM/ACES project puts here. |
| **RCM project** (DaVinci YRGB Color Managed, SDR, timeline Rec.709) | Same frame, same pixel: 0.57456 → **0.33691**. Metadata `GammaSpace.Gamma = 1` (**linear**), `ColorSpace` = timeline primaries (Rec.709 here). Range −0.02…1.11. Every sampled pixel matches the **inverse BT.709 camera OETF** `((V+0.099)/1.099)^(1/0.45)` (input = Rec.709 Scene), to 4–5 digits. |
| Dev loop | **Inspector › Reload does not always pick up an edited .fuse: restart Resolve after each change.** |

**Colour decision (from the two runs):**
- Detection comes from the image's own metadata, with no project API needed. `GammaSpace.Gamma == 1` means scene-linear
  (RCM / ACES), and the gamut comes from the `ColorSpace` chromaticities (Rec.709, DWG, AP1… matched to known primaries).
  Gamma 2.4 / 2.2 means display-referred, non-managed.
- Non-managed: send as is (clamp 0–1), return as is.
- RCM / linear: forward = gamut matrix (timeline → Rec.709) → **output encode** (default Rec.709 g2.4 = the Managed
  viewer, knob: sRGB / g2.2 / BT.709 scene) → clamp → 8-bit. The exact inverse is applied on return. The metadata
  doesn't carry the output space or tone mapping, so that's one knob, defaulting to Rec.709 g2.4.
  Note: g2.4 out isn't the inverse of RCM's BT.709-scene input, so the model sees what the Managed viewer shows (a bit
  brighter than the source file's code values). Picking *BT.709 scene* sends the original code values instead.
  Both options are exactly invertible.
- ACES / DWG-intermediate projects: same path, other primaries. To check with one more probe run if needed.

**Image I/O decision:** Fuse → raw float32 RGBA dump (+ small JSON with size/frame/metadata) → the helper turns it
into PNG/EXR for ComfyUI. Results come back as EXR. The helper converts them to a raw float dump that the Fuse loads
with ffi + SetPixel, or the Fuse reads the EXR with `Clip():GetFrame()`. The ffi path is the safer one: one code
path, no format surprises.

Status 2026-11-20. Machine: Resolve **Free 20.3.2.9**, Windows 11, system Python 3.13 (per-user install),
ComfyUI portable on 8188 (not running during these checks).

## 1. What runs inside Resolve Free

| Route | Free 20.x | Free 21.1+ | Notes |
|---|---|---|---|
| External scripting API (`DaVinciResolveScript`, `fuscript`, MCP servers…) | no | no | Studio only. `scriptapp("Resolve")` returns None in Free. |
| Workspace › Scripts, **Python** | reportedly yes | **no** | Blackmagic's 21.1 update notes (via Puget Systems): *"We have moved the ability to script in Python to the Studio version."* |
| Workspace › Scripts, **Lua** | reportedly yes | unknown | Nobody says whether Lua went too. Don't depend on it. |
| **Fuse** (Lua custom node) | yes | yes as far as anyone reports | Rembg-Fuse, SAM2-Fuse ship for Free. Fuses are image plugins, not "scripting". |
| Child process from a Fuse (`io.popen`, `os.execute`) | yes (Rembg-Fuse does it) | presumably | The child is an ordinary process: system Python, curl.exe… Nothing to do with Resolve's Python. |

**Conclusion:** build the tool as a **Fuse + external helper process**, not as a Resolve script.
That is the only route that survives Free 21.1. It's the same pattern Rembg-Fuse uses, which works in Free:

- Rembg.fuse: `Clip(tmp..".jpg", true):PutFrame(t, img)` writes the frame, then
  `io.popen('start /B /MIN python bg_remover.py in.jpg out.png model 2>&1')`, then
  `Clip(out.png, false):GetFrame(0)` reads the result. It blocks in `Process()`.
- ComfyBridge needs the same, but **non-blocking** (generation takes seconds to minutes) and with **float EXR** both ways.

Resolve also ships `libcurl.dll` and LuaJIT `ffi`, so in principle the Fuse could do HTTP itself. That isn't needed:
the helper does all of the HTTP.

## 2. Reuse of the Nuke code

The ComfyUI side needs no changes: `ComfyUI-ComfyBridge` (Save/Load EXR, Export to ComfyBridge, library routes),
the workflow JSONs and their `_comfy_bridge` metadata, and Comfy Cloud.

Pure-Python modules in `nuke/comfybridge/` with no `nuke` import also carry over almost as they are, and become the
external helper:
`client.py` (local + Cloud HTTP), `workflows.py` (build_prompt, adapt_for_cloud, param specs, versioning),
`sequence.py` (batch / temporal / 8n+1 padding), `models.py`, `meta_check.py` + `meta_schema.json`.

What needs rewriting: `nuke_ui.py` + `templates.py` (~2000 lines). These become:

- `ComfyBridge.fuse` (Lua): the UI knobs, writing the frames, launching the helper, polling its status file, and
  showing the result.
- `comfybridge_helper.py` (system Python): reads a job JSON from the Fuse, does the colour conversion, upload, run,
  wait and download, and writes a status JSON plus the result EXRs. It reuses the modules above.

The library path changes: `COMFY_BRIDGE_WORKFLOWS`, otherwise `~/.nuke/comfy_bridge_workflows`.
For Resolve it would default to `Documents/ComfyBridge/workflows`. The ComfyUI routes already honour the env var.

## 3. Colour in the Fusion page

What the Fuse receives depends on the project's colour science. The probe measures this (section 5).

| Project | MediaIn → Fusion | Viewer | Round-trip |
|---|---|---|---|
| DaVinci YRGB (not managed, the default) | timeline space unchanged. Usually Rec.709 g2.4 / sRGB, **display-referred, 0–1** | as is | Send as is (clamp 0–1, 8-bit). The result comes back as is. This is Nuke's *sRGB* mode, and it's exact apart from 8-bit quantisation. |
| DaVinci YRGB **Color Managed** (RCM) | **linear**, in the timeline gamut (e.g. DaVinci Wide Gamut). MediaOut converts back. | *Managed* view LUT → Rec.709 | Needs a forward and an inverse transform. |
| ACEScct / ACEScc project | linear ACES (AP0/AP1) | Managed / ACES view | Same as RCM. |

How to keep it as clean as in Nuke:

1. **Exactly invertible transform done by the helper, not by Resolve.** The Fuse writes the plate as **float EXR**
   exactly as it received it. The helper (numpy) applies `exposure → gamut matrix (working → Rec.709) →
   sRGB / g2.4 OETF → clamp → 8-bit PNG`. On return it applies the exact inverse to the float result and the Fuse
   outputs scene-linear in the working gamut. That is Nuke's *viewer transform* round-trip with a simple display
   transform: highlights above display white clip, and the existing *send exposure* control fits them in.
2. **Resolve's Managed view uses DaVinci tone mapping**, which can't be inverted exactly from outside. A
   *display (tone-mapped)* option can come later through OCIO (PyOpenColorIO in the helper, or an ACES config when
   the project is ACES). Default to the exact one.
3. **The working space isn't readable from a Fuse in Free** (no project API). It becomes one knob:
   *working space* = `timeline display (Rec.709 / sRGB)`, `linear Rec.709`, `linear DaVinci WG`, `ACEScg`, `ACES2065-1`.
   Auto-guess: max > 1 or min < 0 on the plate → linear. Data passes (depth, mattes) always go raw, as in Nuke.
4. `out_colorspace: acescg` workflows (LTX HDR, LTX inpaint): the helper converts ACEScg → working gamut
   (matrix only), with no display inverse. Same metadata key, same behaviour as Nuke.

## 4. Proposed Fuse design (to validate)

- **Send** (button): from one `Process()` call the Fuse pulls every frame of the range with `InImage:GetSource(t)`
  (the Fuse SDK allows temporal access, to verify). It writes `plate.####.exr` (+ mask / aux) with `Clip()`, writes
  `job.json` (workflow, params, settings), and launches the helper **detached**. It returns immediately.
- While the job runs, `Process()` passes the plate through and the node shows *running 3/10* from `status.json`.
- When done, `Process()` reads `vNNN/result.####.exr` with `Clip()` and outputs it, with the optional keymix over
  the plate for masks. This is Nuke's *show result in this node* mode. A Fuse can't create Loader nodes in Free
  without scripting, so the result lives in the node, plus a *copy path* option for a manual Loader.
- **Parameters:** Fuse inputs are created in `Create()`. Plan: a fixed pool of hidden slots (e.g. 10 number,
  6 text, 4 choice) that are relabelled and shown per workflow through `SetAttrs`/`IC_Visible`. **This is the main
  UI risk; to test early.**
- Comfy Cloud: unchanged (the helper uses `client.py`; the key file is `Documents/ComfyBridge/comfy_cloud_api_key.txt`).
- Run metadata in the EXR header: written by Save EXR (ComfyBridge) as today. *reload parameters* would read the
  header in the helper.

## 5. Probes (run these next)

Installed in the user Fusion folders (`%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\`):

- `Fuses/ComfyBridgeProbe.fuse`: Fusion page › Shift+Space › **ComfyBridge Probe** after a MediaIn, view it,
  tick *run probe*. It checks the Lua runtime, io.popen/os.execute, Python and curl, a detached launch, HTTP to
  ComfyUI (start ComfyUI first), the plate's bit depth, pixel values and min/max, metadata, and a `Clip()`
  write/read of EXR, PNG and TIFF (does a value of 5.0 survive?).
  Log: `%TEMP%\comfybridge_probe\probe_fuse.log`.
- `Scripts/Comp/ComfyBridge Probe (Lua).lua` and `(Python).py`: Workspace › Scripts › Comp. They check whether the
  script route works in Free 20.3: project colour settings, OCIO/CST tools, Saver render, Loader creation.
  Logs `probe_lua.log`, `probe_py.log` in the same folder.

Run the Fuse probe twice: once in a non-managed project and once with DaVinci YRGB Color Managed (or ACES).
That answers section 3 with numbers.

Sources: [Puget: Resolve Free 21.1 scripting changes](https://www.pugetsystems.com/blog/2026/09/10/how-davinci-resolve-free-v21-1-scripting-changes-affect-puget-bench/),
[Rembg-Fuse](https://github.com/Akascape/Rembg-Fuse),
[Mixing Light: Fusion colour management in Resolve 19](https://mixinglight.com/color-grading-tutorials/fusion-color-management-davinci-resolve-19-part-2/),
[BMD forum: MediaIn / MediaOut and timeline space](https://forum.blackmagicdesign.com/viewtopic.php?p=1157360),
Resolve 18.6 manual (steakunderwater mirror), local `Developer/Scripting/README.txt` and `Developer/Fusion Fuse/Fuse Read Me.txt`.
