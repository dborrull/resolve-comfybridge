# Changelog

## 0.1.0 (prototype)
**First version of ComfyBridge for DaVinci Resolve / Fusion, for Resolve Free and Studio.**
- **ComfyBridge** Fuse for the Fusion page: pick a workflow from the ComfyBridge library (the same as Nuke's), load it, set its knobs in the *Params* tab, send a frame range, and the result comes out of the node. *load result* refreshes it; *show* switches between the result and the input.
- **Local ComfyUI or Comfy Cloud** (*server* empty or `cloud`), with *test connection*. Frames mode (one job per frame) and sequence mode (whole range in one job, with chunks), plus a working size.
- **Colour round-trip** from the image metadata Resolve attaches: display-referred projects are sent as they are; colour-managed (RCM / ACES, scene-linear) plates go through exposure, a gamut conversion to Rec.709 and a *send as* curve, and come back through the exact inverse. Data results (depth, mattes) come back raw. Measured in Resolve: a load-and-save workflow returns the plate within one 8-bit step.
- An **external Python helper** (`cb_helper.py`, system Python with numpy and Pillow) does the upload, run, download and colour work. Resolve Free 21.1 has no Python scripting, so the node uses only Lua. It writes the frames as raw float through LuaJIT ffi and runs the helper without a console window. Results are also written as EXR with the run metadata.
- `comfybridge/` (client, workflows, sequence…) is copied from the Nuke version at `6ee60b5`.
- `tools/install.py` copies the Fuse and the helper into Resolve's Fuses folder.
- Not yet: mask input and inpaint, extra inputs, model download, reload parameters from a result, cancel, Mac / Linux testing.
