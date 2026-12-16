# Changelog

## Unreleased
- **Mask and Aux inputs**: inpaint and reference workflows now run. A *Mask* input (white = the area to change; grown by *mask grow*, 8 px) goes to the workflow's mask node, and the result is comped back over the plate through it, softened by *comp feather* (6 px). An *Aux* input feeds the workflow's extra inputs (reference, look still, depth…); a still is fine. The info line says what a workflow needs, and Send says which input is missing.
- **chunk overlap**: video (temporal) workflows such as LTX can now be split with *chunk size*; neighbouring chunks share *chunk overlap* frames (8 by default, at most half a chunk), cross-faded linearly so the joins don't jump. Before, a temporal workflow always ran the whole range in one job. Too long a range for the workflow now suggests a chunk size.
- **Resolve 21**: the node loads again. Resolve 21 reads a Fuse at startup without `package`, so the node no longer uses it, or `require`, until it runs. Tested in Resolve 21.2.1 with Comfy Cloud.
- **ACES projects** (ACEScct / ACEScc): Resolve 21 tags the plate as linear with no primaries; *auto* now reads that as ACEScg, which is what Fusion works in there. Before, the colours were sent as linear Rec.709.
- **send as: ACES 2.0 Rec.709 (approx.)**, the default for ACEScg plates: the model sees about what the ACES 2.0 Rec.709 BT.1886 output shows (before, a plain gamma 2.4 made it lighter and flatter, and clipped everything above 1.0). It is ACES 2.0's tone scale per channel, fitted to Resolve 21.2: mean error 0.011, against 0.14 with gamma 2.4. The round-trip stays exact.
- **plate is: ACEScg (OCIO / ACES)**, for comps that work in ACEScg through the OCIO tools, which leave Resolve's colour tags as they were.
- **Bundled workflows**: `workflows/` has the Nuke library's workflows that work in Resolve today, plus the colour round-trip test. Without a Nuke library, `tools/install.py` adds them to `Documents/ComfyBridge/workflows`, keeping files already there. The README's install steps now cover Comfy Cloud's API key and the library.
- **Licence: GPL-3.0-or-later** (was MIT). Whoever distributes a modified version must publish its source under the same licence. The `comfybridge/` package copied from the Nuke version keeps its MIT licence.
- **reload parameters**: sets the node up as it was for a result: workflow, Params values, frame range and colour settings. *reload from* takes a result EXR (the metadata in its header, so a Nuke result works too) or a job.json; empty means this node's last job. A job of this computer also becomes the node's result again.
- **cancel** next to *Send*: the helper takes this run's jobs off the ComfyUI queue (local or Cloud), stops the one running and closes its window.
- **download models**: a console window lists the model files the chosen workflow needs and the local ComfyUI lacks, then downloads the ones with a known link (resuming a `.part` file) into ComfyUI's models folder, after asking. The folder comes from ComfyUI itself or the setting shared with Nuke (`~/.nuke/comfy_bridge_settings.json`, `models_dir`). Files with no known link are listed to download by hand.

## 0.1.1
- **copy Loader**: puts a Loader for the result EXR sequence on the clipboard; paste it in the Nodes view (Ctrl+V). It is also saved as `result_loader.setting` in the job folder. A Fuse can't add tools itself in Resolve Free, and the Media Pool needs the Studio scripting API.
- **Mattes go to the alpha too**: a data workflow named "Matte …" (or with `"matte": true`) that returns grey RGB now also has it in the alpha.
- **Tidier job folders**: the raw `.cbf` frames go in `vNNN/cache/`, and the plate dumps are deleted when the job ends (about 33 MB a frame at UHD). Older jobs still load.
- **Missing models**: with a local ComfyUI, the helper checks the model files before uploading and lists any that are missing (with their `models/` folder) instead of ComfyUI's validation dump.
- *open folder* opens at once (no console).

## 0.1.0 (prototype)
**First version of ComfyBridge for DaVinci Resolve / Fusion, for Resolve Free and Studio.**
- **ComfyBridge** Fuse for the Fusion page: pick a workflow from the ComfyBridge library (the same as Nuke's), load it, set its knobs in the *Params* tab, send a frame range, and the result comes out of the node. *load result* refreshes it; *show* switches between the result and the input.
- **Local ComfyUI or Comfy Cloud** (*server* empty or `cloud`), with *test connection*. Frames mode (one job per frame) and sequence mode (whole range in one job, with chunks), plus a working size.
- **Colour round-trip** from the image metadata Resolve attaches: display-referred projects are sent as they are; colour-managed (RCM / ACES, scene-linear) plates go through exposure, a gamut conversion to Rec.709 and a *send as* curve, and come back through the exact inverse. Data results (depth, mattes) come back raw. Measured in Resolve: a load-and-save workflow returns the plate within one 8-bit step.
- An **external Python helper** (`cb_helper.py`, system Python with numpy and Pillow) does the upload, run, download and colour work. Resolve Free 21.1 has no Python scripting, so the node uses only Lua. It writes the frames as raw float through LuaJIT ffi and runs the helper without a console window. Results are also written as EXR with the run metadata.
- `comfybridge/` (client, workflows, sequence…) is copied from the Nuke version at `6ee60b5`.
- `tools/install.py` copies the Fuse and the helper into Resolve's Fuses folder.
- Not yet: mask input and inpaint, extra inputs, model download, reload parameters from a result, cancel, Mac / Linux testing.
