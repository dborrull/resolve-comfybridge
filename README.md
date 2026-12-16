![ComfyBridge: ComfyUI workflows inside DaVinci Resolve](docs/comfybridge_resolve_banner.jpg)

# ComfyBridge for DaVinci Resolve / Fusion (v0.1.1, in development)

*By David Borrull, VFX compositor. Repository: `resolve-comfybridge`. GPL-3.0 licence (see [LICENSE](LICENSE)).*

> **🚧 In active development.** It works (Resolve 20.3 and 21.2, local ComfyUI and Comfy Cloud), but expect changes
> and rough edges. Issues and feedback are welcome.

Run ComfyUI workflows (local ComfyUI or Comfy Cloud) on the image in a Fusion comp and get the result out of the
node, with the colour round-trip handled. It's the Resolve port of
[ComfyBridge for Nuke](https://github.com/dborrull/nuke-comfybridge), and it works in **Resolve Free and Studio**.

Status: **in development.** Tested in Resolve Free 20.3 and 21.2.1 on Windows with local ComfyUI 0.38.2 and Comfy
Cloud, using depth, Relight, HDR and a colour round-trip test. See [FEASIBILITY.md](FEASIBILITY.md) for what was measured in Resolve, and
[CHANGELOG.md](CHANGELOG.md).

## Requirements

- DaVinci Resolve (Free or Studio). Tested on Windows.
- Python 3 with `numpy` and `Pillow` (`pip install numpy pillow`). It runs outside Resolve, so Resolve's own Python
  settings don't matter.
- ComfyUI with the ComfyBridge nodes (*Save EXR (ComfyBridge)*, *Export to ComfyBridge*) from
  [ComfyBridge for Nuke](https://github.com/dborrull/nuke-comfybridge), or a Comfy Cloud API key.

## How it works

![ComfyBridge between MediaIn and MediaOut in the Fusion page](docs/node_graph.png)

- `resolve/ComfyBridge.fuse`: the node (Lua). Resolve Free has no Python scripting since 21.1, and Clip() can't write
  files there. So the node dumps the frames itself as raw float (`.cbf`, through LuaJIT ffi) and launches the helper.
- `resolve/ComfyBridge/cb_helper.py`: an external helper, run with the system Python (numpy + Pillow). It does the
  colour conversion, upload, run and download, then writes `result.####.cbf` (read by the node) plus
  `result.####.exr` (scene values, with the ComfyUI metadata in the header) for a Loader.
- `resolve/ComfyBridge/comfybridge/`: copied from the Nuke repo at `6ee60b5` (client, workflows, sequence…).
  Keep the two in sync by hand. It keeps its MIT licence ([its LICENSE](resolve/ComfyBridge/comfybridge/LICENSE)).
- `workflows/`: sample workflows, from the Nuke library at `6ee60b5` (see [Workflows](#workflows)).
- Results go to `Documents/ComfyBridge/resolve/<node id>/v001, v002…` (override: `COMFY_BRIDGE_RESOLVE_OUT`).

## Colour

The node reads the image's own metadata (Resolve tags it):

- `GammaSpace.Gamma` = 2.4 / 2.2: the project isn't colour managed and the image is display-referred. It's sent as
  it is and comes back as it is.
- `Gamma` = 1 (DaVinci YRGB Color Managed): scene-linear in the timeline gamut. On the way out: exposure, gamut to
  Rec.709, then *send as* (default Rec.709 g2.4, like the Managed viewer; *BT.709 scene* sends the source code
  values). On the way back, the exact inverse.
- ACES projects (ACEScct / ACEScc): Fusion works in ACEScg, which Resolve 21 leaves untagged; *auto* takes it as
  such. It's sent as **ACES 2.0 Rec.709 (approx.)**, so the model sees about what the ACES Rec.709 output shows:
  ACES 2.0's tone scale per channel, fitted in Resolve 21.2 (mean error 0.011 on 0–1), and exactly invertible.
- Data results (depth, mattes) come back raw. `out_colorspace: acescg` results are converted ACEScg → timeline gamut.
- **OCIO / ACES comps**: after an *OCIOColorSpace* to ACEScg the image keeps Resolve's tags, so set *plate is* to
  **ACEScg (OCIO / ACES)**. The node then treats the plate as scene-linear ACEScg and returns the result in ACEScg.

## Install

1. Install Python 3 if you don't have it, then its two libraries:

   ```bash
   pip install numpy pillow
   ```

2. Get this repository: `git clone https://github.com/dborrull/resolve-comfybridge.git`, or *Code › Download ZIP*
   on GitHub and unzip it.
3. From its folder, install the node:

   ```bash
   python tools/install.py --apply
   ```

   This copies the node into `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Fuses` and writes the
   Python it runs with to `ComfyBridge/python.txt` (without `--apply` it only lists what would change). Without a
   ComfyBridge for Nuke library it also adds the bundled workflows to `Documents/ComfyBridge/workflows` (files already
   there are kept).
4. Restart Resolve. The node hides Fusion's Edit / Reload buttons: Reload is not reliable.
5. Pick where the workflows run:
   - **Local ComfyUI**: install the ComfyBridge custom nodes (*Save EXR (ComfyBridge)*, *Export to ComfyBridge*)
     from [ComfyBridge for Nuke](https://github.com/dborrull/nuke-comfybridge). **download models** on the node
     fetches the models a workflow needs.
   - **Comfy Cloud**: get an API key from your Comfy account and save it in a text file at
     `Documents/ComfyBridge/comfy_cloud_api_key.txt` (or set `COMFY_API_KEY`). Type `cloud` in the node's *server*.

To update: `git pull` (or a new ZIP), `python tools/install.py --apply` again, and restart Resolve.

### Workflows

The node lists the workflows of a library folder. The first of these that exists is used:

- `COMFY_BRIDGE_WORKFLOWS` (an environment variable with a folder),
- `~/.nuke/comfy_bridge_workflows`: the ComfyBridge for Nuke library, so both share one,
- `Documents/ComfyBridge/workflows`: where the installer puts the bundled ones.

`workflows/` in this repository has the ones that work in Resolve today (depth, matte, relight, edit, HDR, upscale,
outpaint and a colour round-trip test), from the Nuke library. Add your own from ComfyUI with *Export to
ComfyBridge*, then press **refresh library** on the node.

## Use

<img src="docs/inspector.png" alt="The ComfyBridge node's Inspector: server, workflow, frames, colour, send, results, reload and status" width="380" align="right">

1. Fusion page › Shift+Space › **ComfyBridge**, after a MediaIn. View it.
2. *server*: empty means local `127.0.0.1:8188`, `cloud` means Comfy Cloud. **test connection** checks it.
3. Pick a **workflow**, then **load workflow**. Its knobs appear in the **Params** tab. A list option can be picked
   from the dropdown beside it, or typed (the name, part of it, or its number). With a local ComfyUI,
   **download models** lists the model files the workflow needs that ComfyUI lacks and downloads the ones with a
   known link, after asking.
4. Set the frame range (*current frame only* / *use comp range*), then **Send to ComfyUI**. Keep the node in a
   viewer, because the node can only read frames while it renders. A *ComfyBridge* console window shows the progress;
   **cancel** stops it.
   Video workflows (LTX…) take the whole range in one job; for a long shot, set *chunk size* (for example 49)
   and the chunks share *chunk overlap* frames (8 by default), cross-faded so the joins don't jump.
5. **load result**: the node outputs the result (*show* › *input* to compare). The status box at the bottom says
   which frames have a result and where the viewer is.
6. **copy Loader** puts a Loader for the result EXRs on the clipboard: Ctrl+V in the Nodes view. (Resolve Free
   doesn't let a Fuse add nodes or reach the Media Pool.) **open folder** shows the job folder: the EXRs are at the
   top, the node's raw frames in `cache/`.
7. **Mask and Aux inputs**, for the workflows that ask for them (the info line under *workflow* says *needs: …*):
   - **Mask** (white = the area to change): a Polygon, a Rectangle or any image (its alpha, or its grey when it
     is opaque). It is grown by *mask grow* before it is sent, and the result is comped back over the plate
     through the grown mask, softened by *comp feather* (the EXRs get the comp too). Inpaint workflows.
   - **Aux**: an extra image such as a reference (Wan VACE, Qwen Edit), a look still (LTX layout) or a depth
     pass (ControlNet). A still is fine: the nearest frame it has is used, and sequences use the first one.
8. **reload parameters** sets the node up as it was for a result (workflow, Params, frames, colour). Pick the
   result's EXR in *reload from* (a Nuke ComfyBridge EXR works too), or leave it empty for this node's last job.

<br clear="right">

## Not yet (Nuke features to port)

Picking a layer (AOV) for an extra input, chunk retry, and Mac / Linux testing.
