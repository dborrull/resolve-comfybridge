# ComfyBridge for DaVinci Resolve - by David Borrull
# GPL-3.0-or-later - Copyright (c) 2026 David Borrull. See LICENSE.
"""External helper of the ComfyBridge Fuse. Runs with the system Python (numpy + PIL),
outside Resolve: Resolve Free has no Python scripting since 21.1, and Fuses cannot
do HTTP or write image files on their own. The Fuse launches it with io.popen /
start and talks to it through files.

    cb_helper.py index    --out FILE                      library -> FILE (lines)
    cb_helper.py describe --workflow PATH --server S --out FILE
    cb_helper.py test     --server S --out FILE
    cb_helper.py run      JOBDIR                          (in its own console window)

Lines written for the Fuse: fields separated by TAB; TAB, newline and backslash
inside values are escaped as \\t, \\n, \\\\.
"""

import argparse
import json
import os
import struct
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import cb_colour  # noqa: E402
import cb_io  # noqa: E402
from comfybridge import models as cb_models  # noqa: E402
from comfybridge import sequence as seq  # noqa: E402
from comfybridge.client import ComfyClient, ComfyError, is_cloud  # noqa: E402
from comfybridge.workflows import (SAVE_TYPES, adapt_for_cloud, apply_server_options,  # noqa: E402
                                   build_prompt, cloud_unsupported, find_node, library_kind,
                                   load_workflow, output_images, param_specs,
                                   resolve_model_files, scan_library, slot_specs, wait_for)
from comfybridge.workflows import SLOT_FROM  # noqa: E402

VERSION = "0.1.1"

# parameter slots of the Fuse (must match ComfyBridge.fuse)
SLOTS = {"num": 10, "text": 4, "combo": 6, "bool": 4}


# ---- small utils -------------------------------------------------------------
def esc(v):
    s = "" if v is None else str(v)
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "").replace("\n", "\\n")


def write_lines(path, rows):
    text = "\n".join("\t".join(esc(f) for f in r) for r in rows) + "\n"
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if os.path.exists(path):
        os.remove(path)
    os.rename(tmp, path)


def library_dir():
    """COMFY_BRIDGE_WORKFLOWS, else the Nuke library (shared with Export to ComfyBridge),
    else Documents/ComfyBridge/workflows."""
    env = os.environ.get("COMFY_BRIDGE_WORKFLOWS")
    if env:
        return env
    nuke = os.path.join(os.path.expanduser("~"), ".nuke", "comfy_bridge_workflows")
    if os.path.isdir(nuke):
        return nuke
    return os.path.join(os.path.expanduser("~"), "Documents", "ComfyBridge", "workflows")


def server_of(s):
    s = (s or "").strip()
    return s or "127.0.0.1:8188"


# ---- index / describe / test -----------------------------------------------
def cmd_index(args):
    folder = library_dir()
    rows = [("dir", folder)]
    for name, path in sorted(scan_library(folder).items(), key=lambda kv: kv[0].lower()):
        try:
            _wf, meta = load_workflow(path)
        except Exception:
            continue
        rows.append(("wf", os.path.basename(path), name, library_kind(meta),
                     (meta.get("description") or "").split("\n")[0][:200]))
    write_lines(args.out, rows)


def find_workflow(ref):
    """A library file name or a full path."""
    if os.path.isfile(ref):
        return ref
    p = os.path.join(library_dir(), ref)
    if os.path.isfile(p):
        return p
    raise ComfyError("Workflow not found: %s" % ref)


def needs(meta):
    """What the workflow needs on the node's Mask / Aux inputs, for its info line."""
    out = []
    if meta.get("mask_node"):
        out.append("Mask input (white = the area to change)")
    aux = [str(d.get("label") or d.get("node")) for d in (meta.get("inputs") or [])
           if str(d.get("from", "plate")).lower() == "aux"]
    if aux:
        out.append("Aux input: " + ", ".join(aux))
    return out


def specs_with_server(wf, meta, server, offline_ok=True):
    specs = param_specs(wf, meta)
    note = ""
    try:
        client = ComfyClient(server, timeout=5)
        missing = apply_server_options(wf, specs, client.object_info)
        if missing and client.cloud:
            # Comfy Cloud's lists leave out some files it has (the Alpha-Gen LoRA runs there)
            note = "not in Comfy Cloud's lists (it may still run): " + "; ".join(missing)
        elif missing:
            note = "not on the server: " + "; ".join(missing)
    except Exception as e:
        if not offline_ok:
            raise
        note = "model lists not read (%s)" % str(e).split("\n")[0]
    return specs, note


def slot_kind(spec):
    if spec["type"] == "bool":
        return "bool"
    if spec["type"] in ("int", "float"):
        return "num"
    if spec.get("options"):
        return "combo"
    return "text"


def assign_slots(specs):
    """[(kind, index 1.., spec)] and the specs left out (more than the Fuse has)."""
    used = dict((k, 0) for k in SLOTS)
    out, left = [], []
    for s in specs:
        k = slot_kind(s)
        if used[k] < SLOTS[k]:
            used[k] += 1
            out.append((k, used[k], s))
        elif k == "combo" and used["text"] < SLOTS["text"]:
            used["text"] += 1
            out.append(("text", used["text"], s))
        else:
            left.append(s)
    return out, left


def cmd_describe(args):
    write_lines(args.out, describe(args.workflow, args.server)[0])


def describe(workflow, server):
    """(rows for the node, specs) of a workflow."""
    path = find_workflow(workflow)
    wf, meta = load_workflow(path)
    specs, note = specs_with_server(wf, meta, server_of(server))
    slots, left = assign_slots(specs)
    kind = seq.sequence_kind(meta)
    rows = [("meta", "file", os.path.basename(path)),
            ("meta", "name", meta.get("name") or os.path.splitext(os.path.basename(path))[0]),
            ("meta", "desc", (meta.get("description") or "")[:600]),
            ("meta", "output", meta.get("output", "data")),
            ("meta", "sequence", kind),
            ("meta", "mode", "sequence" if kind == seq.SEQ_TEMPORAL else "frames"),
            ("meta", "work_size", int(meta.get("work_size") or 0)),
            ("meta", "send_exposure", 0 if meta.get("send_exposure") is False else 1)]
    if note:
        rows.append(("meta", "warn", note))
    if needs(meta):
        rows.append(("meta", "needs", "; ".join(needs(meta))))
    if left:
        rows.append(("meta", "warn", "%d parameters do not fit in the node: %s"
                     % (len(left), ", ".join(s["label"] for s in left))))
    if is_cloud(server_of(server)) and cloud_unsupported(wf):
        rows.append(("meta", "warn", "not for Comfy Cloud: " + ", ".join(cloud_unsupported(wf))))
    for kind_, i, s in slots:
        tip = s.get("tooltip") or ""
        if kind_ == "num":
            lo, hi = s.get("min"), s.get("max")
            d = s["default"]
            if lo is None:
                lo = 0 if s["type"] == "int" else min(0.0, float(d))
            if hi is None:
                hi = max(float(d) * 2, 1.0) if s["type"] == "float" else max(int(d) * 2, 10)
                if s["input"] in ("seed", "noise_seed"):
                    hi = max(1000, int(d))
            rows.append(("slot", "num", i, s["knob"], s["label"], d, lo, hi,
                         1 if s["type"] == "int" else 0, tip))
        elif kind_ == "bool":
            rows.append(("slot", "bool", i, s["knob"], s["label"], 1 if s["default"] else 0, tip))
        elif kind_ == "combo":
            opts = [str(o) for o in s["options"]]
            d = str(s["default"])
            idx = opts.index(d) if d in opts else 0
            rows.append(("slot", "combo", i, s["knob"], s["label"], idx, "\x1f".join(opts), tip))
        else:
            rows.append(("slot", "text", i, s["knob"], s["label"], s["default"], tip))
    return rows, specs


# ---- recall: set the node up as it was for a result ---------------------------
def exr_header_attrs(path):
    """String attributes of an EXR header, without reading the pixels."""
    with open(path, "rb") as f:
        buf = f.read(8 << 20)
        while True:
            try:
                attrs, _ = cb_io._parse_header(buf)
                break
            except (IndexError, struct.error):
                more = f.read(32 << 20)
                if not more:
                    raise
                buf += more
    return dict((k, v[1].decode("utf-8", "replace")) for k, v in attrs.items() if v[0] == "string")


def recall_info(path):
    """(workflow file, {knob or "node.input": value}, settings, Resolve job folder or "", source text).
    path: a job folder, its job.json, or a result EXR (Resolve or Nuke)."""
    path = path.strip().strip('"')
    d = path if os.path.isdir(path) else os.path.dirname(path)
    jf = os.path.join(d, "job.json")
    if os.path.isfile(jf) and (os.path.isdir(path) or path.lower().endswith((".json", ".exr"))):
        with open(jf, "r", encoding="utf-8") as f:
            j = json.load(f)
        if j.get("workflow"):
            vals = dict(j.get("params") or {})
            try:
                snap = json.loads(j.get("params_snapshot") or "null")
            except ValueError:
                snap = None
            if isinstance(snap, dict) and isinstance(snap.get("params"), dict):
                vals.update(snap["params"])
            return j["workflow"], vals, j.get("settings") or {}, d, "job " + os.path.basename(d)
    if not path.lower().endswith(".exr") or not os.path.isfile(path):
        raise ComfyError("Pick a ComfyBridge result EXR or job folder: " + path)
    info = exr_header_attrs(path).get("comfybridge")
    if not info:
        raise ComfyError("No ComfyBridge metadata in this EXR (made before ComfyBridge stored it, "
                         "or another program rewrote it): " + path)
    info = json.loads(info)
    settings = info.get("knobs") if info.get("host") == "resolve" else {}
    if not settings and info.get("frames"):
        settings = {"first": info["frames"][0], "last": info["frames"][-1]}
    src = "%s, node %s, %s" % (info.get("host") or "nuke", info.get("node", "?"), info.get("time", "?"))
    return info.get("workflow") or "", info.get("params") or {}, settings or {}, "", src


def cmd_recall(args):
    wf_ref, vals, settings, jobdir, src = recall_info(args.path)
    if not wf_ref:
        raise ComfyError("The result does not say which workflow made it.")
    rows, specs = describe(os.path.basename(wf_ref.replace("\\", "/")), args.server)
    found, used = [], set()
    for sp in specs:
        key = "%s.%s" % (sp["node"], sp["input"])
        for k in (sp["knob"], key):
            if k in vals:
                found.append(("value", sp["knob"], vals[k]))
                used.add(k)
                break
    lost = sorted(k for k in vals if k not in used and "." in k)
    rows.append(("meta", "from", src))
    rows.append(("meta", "jobdir", jobdir))
    if lost:
        rows.append(("meta", "lost", ", ".join(lost)))
    for k, v in sorted(settings.items()):
        rows.append(("set", k, v))
    write_lines(args.out, rows + found)


def cmd_test(args):
    server = server_of(args.server)
    c = ComfyClient(server, timeout=5)
    try:
        info = c.check()
        if c.cloud:
            msg = "Comfy Cloud OK (%s)" % (info.get("email") or info.get("name") or "key accepted")
        else:
            msg = "ComfyUI %s OK at %s" % (info.get("system", {}).get("comfyui_version", "?"), c.base)
        rows = [("ok", msg)]
    except Exception as e:
        rows = [("error", str(e).split("\n")[0])]
    write_lines(args.out, rows)


# ---- run ---------------------------------------------------------------------
CACHE = "cache"   # raw float frames (.cbf) shared with the node; the EXRs stay at the top of the job folder


def plan_chunks(frames, size, overlap, kind):
    """Chunks of a sequence run: [frames] when not split. Temporal (video) workflows can be split too,
    with `overlap` frames shared by neighbouring chunks (cross-faded afterwards); the last one may be shorter."""
    frames, size = list(frames), int(size or 0)
    if kind not in (seq.SEQ_BATCH, seq.SEQ_TEMPORAL) or size <= 0 or size >= len(frames):
        return [frames]
    overlap = max(0, min(int(overlap or 0), size // 2)) if kind == seq.SEQ_TEMPORAL else 0
    chunks, start = [], 0
    while True:
        chunks.append(frames[start:start + size])
        if start + size >= len(frames):
            return chunks
        start += size - overlap


def chunk_weights(chunks):
    """{frame: [(chunk index, weight), ...]}, weights adding up to 1. Where a chunk starts on frames that
    earlier chunks already have, it fades in linearly across them (t / (L + 1), t = 1..L)."""
    w = {}
    for ci, chunk in enumerate(chunks):
        shared = [f for f in chunk if f in w]
        for t, f in enumerate(shared, 1):
            a = t / (len(shared) + 1.0)
            w[f] = [(k, x * (1 - a)) for k, x in w[f]] + [(ci, a)]
        for f in chunk:
            if f not in w:
                w[f] = [(ci, 1.0)]
    return w


def read_blend(parts):
    """[(file, weight)] -> (image, attrs of the first file): the weighted sum of the files."""
    img, attrs = cb_io.read_image(parts[0][0])
    if len(parts) == 1:
        return img, attrs
    acc = img.astype(np.float64) * parts[0][1]
    for path, wt in parts[1:]:
        other = cb_io.read_image(path)[0]
        if other.shape != img.shape:
            raise ComfyError("Chunks returned different sizes (%s, %s)." % (img.shape, other.shape))
        acc += other * wt
    return acc.astype(np.float32), attrs


def plate_path(job, f):
    p = job.path(CACHE, "plate.%04d.cbf" % f)
    return p if os.path.exists(p) else job.path("plate.%04d.cbf" % f)   # jobs from before the cache folder


def input_path(job, kind, f):
    """Frames the Fuse dumped from its Mask / Aux inputs (kind "mask" or "aux")."""
    return job.path(CACHE, "%s.%04d.cbf" % (kind, f))


def nearest_input(job, kind, f, frames):
    """The input's dump at frame f, else the nearest one (a still on Aux may exist at one frame only)."""
    if os.path.exists(input_path(job, kind, f)):
        return input_path(job, kind, f)
    have = [g for g in frames if os.path.exists(input_path(job, kind, g))]
    return input_path(job, kind, min(have, key=lambda g: abs(g - f))) if have else None


def mask_channel(img, size=None):
    """Mask (H, W) 0-1 from a dumped image: its alpha, or its grey (R) when the image is opaque."""
    m = img[..., 3] if img.shape[2] > 3 else img[..., 0]
    if img.shape[2] > 3 and float(m.min()) > 0.999:
        m = img[..., 0]
    m = np.clip(m, 0.0, 1.0).astype(np.float32)
    if size and (m.shape[1], m.shape[0]) != tuple(size):
        m = np.clip(cb_io.resize(m[..., None], size[0], size[1])[..., 0], 0.0, 1.0)
    return m


def _dilate(m, r):
    """Max over a (2r+1) square, separable."""
    for axis in (0, 1):
        out = m.copy()
        for k in range(1, r + 1):
            fwd = np.roll(m, k, axis)
            back = np.roll(m, -k, axis)
            if axis == 0:
                fwd[:k], back[-k:] = m[:1], m[-1:]
            else:
                fwd[:, :k], back[:, -k:] = m[:, :1], m[:, -1:]
            np.maximum(out, fwd, out=out)
            np.maximum(out, back, out=out)
        m = out
    return m


def grow(m, px):
    """Grow (px > 0) or shrink (px < 0) a mask, in pixels."""
    px = int(px or 0)
    if px > 0:
        return _dilate(m, px)
    if px < 0:
        return 1.0 - _dilate(1.0 - m, -px)
    return m


def soften(m, px):
    """About a Gaussian blur of `px` pixels: three box blurs (edges held)."""
    r = int(round(float(px or 0) / 3.0))
    if r <= 0:
        return m
    for _ in range(3):
        for axis in (0, 1):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (r + 1, r)
            c = np.cumsum(np.pad(m, pad, mode="edge"), axis=axis, dtype=np.float64)
            hi = c[2 * r + 1:] if axis == 0 else c[:, 2 * r + 1:]
            lo = c[:-(2 * r + 1)] if axis == 0 else c[:, :-(2 * r + 1)]
            m = ((hi - lo) / (2 * r + 1)).astype(np.float32)
    return m


def check_models_present(job, client, no_model, params):
    """Stop before uploading when the server lacks a model file the workflow loads (a model
    picked in Params instead is fine). Comfy Cloud lists models unreliably: only logged there."""
    catalog = cb_models.load_catalog()
    lines = []
    for m in no_model:   # "node.input: file"
        where, _, val = m.partition(": ")
        nid, _, inp = where.partition(".")
        if (nid, inp) in params and params[(nid, inp)] != val:
            continue
        name = cb_models.basename(val)
        entry = catalog.get(name, {})
        folder = entry.get("folder") or cb_models.MODEL_INPUTS.get(inp, "")
        url = entry.get("url") or entry.get("page") or ""
        lines.append("  models/%s/%s%s" % (folder, name, ("\n    " + url) if url else ""))
        job.log("model not found on the server: " + m)
    if lines and not client.cloud:
        raise ComfyError("%s does not have the model(s) this workflow needs:\n%s\n"
                         "Press 'download models' on the node (or install them by hand), or set server to 'cloud'."
                         % (client.label, "\n".join(lines)))


def stop_jobs(client, pending):
    """Take this run's waiting jobs off the queue, then stop the one running (local and Cloud)."""
    if pending and not client.cloud:
        try:
            client._post_json("/queue", {"delete": list(pending)})
        except Exception:
            pass
    client.interrupt(pending)


def is_matte(meta, is_data):
    """True when the result is a matte: "matte": true in the metadata, or a data workflow named "Matte ..."."""
    if meta.get("matte") is not None:
        return bool(meta.get("matte"))
    return is_data and str(meta.get("name") or "").lower().startswith("matte")


class Job(object):
    def __init__(self, jobdir):
        self.dir = jobdir
        with open(os.path.join(jobdir, "job.json"), "r", encoding="utf-8") as f:
            self.j = json.load(f)
        self.log_f = open(os.path.join(jobdir, "job.log"), "a", encoding="utf-8")

    def path(self, *p):
        return os.path.join(self.dir, *p)

    def log(self, msg):
        line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
        print(line)
        self.log_f.write(line + "\n")
        self.log_f.flush()

    def cancelled(self):
        """The node's cancel button writes <job>/cancel."""
        return os.path.exists(self.path("cancel"))

    def check(self):
        if self.cancelled():
            raise KeyboardInterrupt()
        return False

    def status(self, state, msg):
        """state: running / done / error / cancelled. One line the Fuse shows."""
        if state == "running":
            self.check()
        self.log(msg)
        with open(self.path("status.txt"), "w", encoding="utf-8") as f:
            f.write("%s\t%s\n" % (state, esc(msg)))


def work_dims(w, h, ws):
    if not ws or ws <= 0:
        return w, h
    s = float(ws) / max(w, h)
    return max(32, int(np.floor(w * s / 32 + 0.5)) * 32), max(32, int(np.floor(h * s / 32 + 0.5)) * 32)


def param_values(job_params, specs):
    """{(node, input): value} from the Fuse's values (keyed by spec knob id)."""
    by_knob = dict((s["knob"], s) for s in specs)
    out = {}
    for knob, val in (job_params or {}).items():
        s = by_knob.get(knob)
        if not s:
            continue
        t = s["type"]
        try:
            if t == "bool":
                v = bool(val) and val not in ("0", "false")
            elif t == "int":
                v = int(round(float(val)))
            elif t == "float":
                v = float(val)
            else:
                v = str(val)
        except (TypeError, ValueError):
            continue
        out[(s["node"], s["input"])] = v
        for a in s.get("also") or []:
            out[(a[0], a[1])] = v
    return out


def run(job):
    j = job.j
    t0 = time.time()
    server = server_of(j.get("server"))
    client = ComfyClient(server)
    job.status("running", "Connecting to %s" % client.label)
    client.check()

    path = find_workflow(j["workflow"])
    wf, meta = load_workflow(path)
    if client.cloud and cloud_unsupported(wf):
        adapt_for_cloud(wf)  # raises with the list
    no_model = resolve_model_files(wf, client.object_info)
    mask_id = str(meta.get("mask_node") or "")
    slots = slot_specs(wf, meta)
    if mask_id and mask_id not in wf:
        raise ComfyError("The workflow metadata names mask node '%s', which does not exist." % mask_id)
    taken = set([mask_id] + [sl["node"] for sl in slots]) - {""}
    load_id = find_node(wf, str(meta.get("plate_node") or ""), ("LoadImage",), exclude=taken)
    save_id = find_node(wf, str(meta.get("save_node") or ""), SAVE_TYPES)
    specs = param_specs(wf, meta)
    # values read by the node's panel at Send (reliable); the render-side read is the fallback
    knobs, warnings = j.get("params") or {}, j.get("param_warnings") or []
    try:
        snap = json.loads(j.get("params_snapshot") or "null")
    except ValueError:
        snap = None
    if isinstance(snap, dict) and isinstance(snap.get("params"), dict):
        knobs = dict(knobs, **snap["params"])
        warnings = snap.get("bad") or []
    params = param_values(knobs, specs)
    for w in warnings:
        job.log("could not read %s in the node: the workflow default is used" % w)
    for (nid, inp), v in sorted(params.items()):
        job.log("param %s.%s = %s" % (nid, inp, (str(v)[:80] + "...") if len(str(v)) > 80 else v))
    check_models_present(job, client, no_model, params)

    out_type = j.get("output", "auto")
    is_data = (meta.get("output", "data") == "data") if out_type == "auto" else out_type == "data"
    exposure = float(j.get("exposure") or 0.0)
    if meta.get("send_exposure") is False and exposure:
        job.log("send exposure set to 0: this workflow does not keep the exposure it gets")
        exposure = 0.0
    rt = cb_colour.RoundTrip(j.get("gamma"), j.get("colorspace"), j.get("send", "auto"),
                             exposure, j.get("project", "auto"))
    job.log("colour: " + rt.describe() + ("; result is data (raw)" if is_data else ""))

    frames = [int(f) for f in j["frames"]]
    mode = j.get("mode", "frames")
    kind = seq.sequence_kind(meta)
    chunk_size, overlap = int(j.get("chunk") or 0), int(j.get("overlap") or 0)
    if mode == "sequence":
        split = kind == seq.SEQ_TEMPORAL and 0 < chunk_size < len(frames)
        mx = int(seq.constraints(meta).get("max_frames") or 0)
        if kind == seq.SEQ_TEMPORAL and mx and not split and len(frames) > mx:
            raise ComfyError("This workflow takes at most %d frames in one job (range: %d).\n"
                             "Set a chunk size of %d or less, with an overlap of about 8 frames." % (mx, len(frames), mx))
        seq.check_mode(kind, chunk_size if split else len(frames), meta)

    has_mask = any(os.path.exists(input_path(job, "mask", f)) for f in frames)
    has_aux = any(os.path.exists(input_path(job, "aux", f)) for f in frames)
    if (mask_id or any(SLOT_FROM[sl["from"]] == "mask" for sl in slots)) and not has_mask:
        raise ComfyError("This workflow needs a mask: connect one to the node's Mask input "
                         "(white = the area to change), then Send again.")
    aux_slots = [sl["label"] for sl in slots if SLOT_FROM[sl["from"]] == "aux"]
    if aux_slots and not has_aux:
        raise ComfyError("This workflow needs an image on the node's Aux input (%s), then Send again."
                         % ", ".join(aux_slots))
    if has_mask and not mask_id:
        job.log("this workflow has no mask node: the Mask input is only used for the comp over the plate")
    mask_grow = int(j.get("mask_grow", 8) or 0)
    comp = has_mask and j.get("comp_over_plate", True) is not False and not is_data   # ("comp" is the comp's name)
    feather = float(j.get("comp_feather", 6) or 0)

    name = j.get("node_name") or "ComfyBridge"

    # 1. plate frames -> display PNGs (and the mask, grown and softened like Nuke's)
    in_dir = job.path("_in")
    os.makedirs(in_dir, exist_ok=True)
    plate_png, plate_size, alphas, mask_png = {}, None, {}, {}
    work = None
    for i, f in enumerate(frames):
        job.status("running", "Preparing frame %d (%d/%d)" % (f, i + 1, len(frames)))
        img = cb_io.read_cbf(plate_path(job, f))
        plate_size = (img.shape[1], img.shape[0])
        work = work_dims(plate_size[0], plate_size[1], int(j.get("work_size") or 0))
        disp = rt.to_display(img[..., :3])
        disp = cb_io.resize(disp, work[0], work[1])
        p = os.path.join(in_dir, "plate.%04d.png" % f)
        cb_io.write_png8(p, disp)
        plate_png[f] = p
        alphas[f] = img[..., 3]
        if mask_id and has_mask:
            m = soften(grow(mask_channel(cb_io.read_cbf(nearest_input(job, "mask", f, frames)), plate_size),
                            mask_grow), 2)
            m = cb_io.resize(np.repeat(m[..., None], 4, axis=2), work[0], work[1])
            mask_png[f] = os.path.join(in_dir, "mask.%04d.png" % f)
            cb_io.write_png8(mask_png[f], m)

    def slot_files(f):
        """{workflow node: local file} for the extra inputs at frame f."""
        out = {}
        for sl in slots:
            src = SLOT_FROM[sl["from"]]
            if src == "plate":
                img = cb_io.read_cbf(plate_path(job, f))
            elif src == "aux":
                img = cb_io.read_cbf(nearest_input(job, "aux", f, frames))
            else:
                m = mask_channel(cb_io.read_cbf(nearest_input(job, "mask", f, frames)), plate_size)
                img = np.dstack([m, m, m, np.ones_like(m)])
            rgb = img[..., :3]
            if not sl["exr"]:
                rgb = rt.to_display_data(rgb) if sl["data"] else rt.to_display(rgb)
            if sl["mono"]:
                rgb = np.repeat(rgb.mean(axis=2, keepdims=True), 3, axis=2)
            w, h = (work if (rgb.shape[1], rgb.shape[0]) == plate_size
                    else work_dims(rgb.shape[1], rgb.shape[0], int(j.get("work_size") or 0)))
            rgb = cb_io.resize(rgb, w, h)
            dst = os.path.join(in_dir, "x%d.%04d.%s" % (sl["n"], f, "exr" if sl["exr"] else "png"))
            (cb_io.write_exr if sl["exr"] else cb_io.write_png8)(dst, rgb)
            out[sl["node"]] = dst
        return out

    def upload_slots(f, tag):
        return dict((nid, client.upload_image(path, "%s_%s_x%s%s" % (name, tag, nid, os.path.splitext(path)[1])))
                    for nid, path in slot_files(f).items())

    info_base = {"version": VERSION, "host": "resolve", "node": name, "comp": j.get("comp", ""),
                 "workflow": os.path.basename(path), "workflow_name": meta.get("name") or "",
                 "server": "cloud" if client.cloud else "local",
                 "params": dict(("%s.%s" % k, v) for k, v in sorted(params.items())),
                 "knobs": j.get("settings") or {}, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}

    def info(chunk):
        d = dict(info_base)
        d["frames"] = [chunk[0], chunk[-1]]
        return json.loads(json.dumps(d, default=str))

    out_dir = job.path("_out")
    os.makedirs(out_dir, exist_ok=True)
    results = {}   # output frame number -> [(downloaded file, weight)] (more than one where chunks overlap)
    label = "Comfy Cloud" if client.cloud else "ComfyUI"
    pending = []
    try:
        if mode == "sequence":
            ratio = seq.frame_ratio(meta)
            cons = seq.constraints(meta)
            chunks = plan_chunks(frames, chunk_size, overlap, kind)
            if ratio != 1 and len(chunks) > 1:
                job.log("this workflow changes the frame count: whole range in one job")
                chunks = [list(frames)]
            weights = chunk_weights(chunks)
            if len(chunks) > 1:
                shared = sum(1 for f in weights if len(weights[f]) > 1)
                job.log("%d chunks of up to %d frames%s" % (len(chunks), max(len(c) for c in chunks),
                        (", %d frame(s) shared and cross-faded" % shared) if shared else ""))
            uploaded, umask = {}, {}
            for i, f in enumerate(frames):
                job.status("running", "Uploading frame %d (%d/%d)" % (f, i + 1, len(frames)))
                uploaded[f] = client.upload_image(plate_png[f], "%s_seq_%04d.png" % (name, f))
                if f in mask_png:
                    umask[f] = client.upload_image(mask_png[f], "%s_seq_%04d_mask.png" % (name, f))
            extra = upload_slots(frames[0], "seq") if slots else {}   # extra inputs: once, from the first frame
            prompts = []
            for ci, chunk in enumerate(chunks):
                names, _ = seq.pad_names([uploaded[f] for f in chunk], cons.get("frames_rule"))
                mnames = seq.pad_names([umask[f] for f in chunk], cons.get("frames_rule"))[0] if umask else None
                p = build_prompt(wf, load_id, save_id, names[0], "comfy_bridge/%s_seq_c%02d" % (name, ci),
                                 is_data, True, params, mask_id if mnames else None,
                                 mnames[0] if mnames else None, extra)
                p = seq.expand_to_sequence(p, load_id, names, mask_id if mnames else None, mnames)
                batch_id = ("cbseq_%s_b00" % load_id) if len(names) <= seq.BATCH_MAX else ("cbseq_%s_ball" % load_id)
                if batch_id in p:
                    seq.apply_size_multiple(p, batch_id, save_id, work[0], work[1], cons.get("size_multiple"),
                                            float(meta.get("output_scale", 1) or 1))
                prompts.append(adapt_for_cloud(p) if client.cloud else p)
            with open(job.path("prompt.json"), "w", encoding="utf-8") as fp:
                json.dump(prompts[0], fp, indent=1)
            jobs = [client.queue(p, info(c)) for p, c in zip(prompts, chunks)]
            pending = list(jobs)
            first_out = frames[0]
            for ci, chunk in enumerate(chunks):
                job.status("running", "%s working on frames %d-%d (job %d/%d)"
                           % (label, chunk[0], chunk[-1], ci + 1, len(chunks)))
                hist = wait_for(client, jobs[ci], is_cancelled=job.check, pending=jobs[ci:])
                imgs = output_images(hist, save_id)
                nums = seq.output_frames(chunk, len(imgs), ratio, first_out)
                for num, im in zip(nums, imgs):
                    ext = os.path.splitext(im["filename"])[1].lower() or ".png"
                    wt = dict(weights.get(num, [])).get(ci, 1.0)
                    multi = len(weights.get(num, [])) > 1
                    dst = "result.%04d%s%s" % (num, (".c%02d" % ci) if multi else "", ext)
                    results.setdefault(num, []).append((client.download(im, os.path.join(out_dir, dst)), wt))
                first_out = (nums[-1] + 1) if nums else first_out
                pending = jobs[ci + 1:]
        else:
            jobs = []
            for i, f in enumerate(frames):
                job.status("running", "Uploading frame %d (%d/%d)" % (f, i + 1, len(frames)))
                img_name = client.upload_image(plate_png[f], "%s_%04d.png" % (name, f))
                mask_name = (client.upload_image(mask_png[f], "%s_%04d_mask.png" % (name, f))
                             if f in mask_png else None)
                extra = upload_slots(f, "%04d" % f) if slots else {}
                p = build_prompt(wf, load_id, save_id, img_name, "comfy_bridge/%s_%04d" % (name, f),
                                 is_data, True, params, mask_id if mask_name else None, mask_name, extra)
                if client.cloud:
                    p = adapt_for_cloud(p)
                if not jobs:
                    with open(job.path("prompt.json"), "w", encoding="utf-8") as fp:
                        json.dump(p, fp, indent=1)
                jobs.append((f, client.queue(p, info([f]))))
                pending = [x[1] for x in jobs]
            for i, (f, pid) in enumerate(jobs):
                job.status("running", "%s working on frame %d (%d/%d)" % (label, f, i + 1, len(jobs)))
                hist = wait_for(client, pid, is_cancelled=job.check, pending=[x[1] for x in jobs[i:]])
                imgs = output_images(hist, save_id)
                if not imgs:
                    raise ComfyError("Frame %d returned no image." % f)
                ext = os.path.splitext(imgs[0]["filename"])[1].lower() or ".png"
                results[f] = [(client.download(imgs[0], os.path.join(out_dir, "result.%04d%s" % (f, ext))), 1.0)]
                pending = [x[1] for x in jobs[i + 1:]]
    except KeyboardInterrupt:
        stop_jobs(client, pending)
        raise

    # 3. back to the plate's space -> raw frames for the Fuse (+ EXR for a Loader)
    if not results:
        raise ComfyError("Nothing came back from %s." % label)
    named = None if is_data else meta.get("out_colorspace")
    match = meta.get("match_format", True) is not False
    if j.get("match_format") in ("on", "off"):
        match = j["match_format"] == "on"
    matte = is_matte(meta, is_data)
    if matte:
        job.log("matte workflow: the result goes to the alpha too")
    os.makedirs(job.path(CACHE), exist_ok=True)
    size = None
    for i, (num, parts) in enumerate(sorted(results.items())):
        job.status("running", "Converting frame %d (%d/%d)" % (num, i + 1, len(results)))
        img, attrs = read_blend(parts)
        rgb, a = img[..., :3], img[..., 3:4]
        if is_data:
            out_rgb = rgb
        elif named:
            out_rgb = rt.from_named(rgb, named)
        else:
            out_rgb = rt.from_display(rgb)
        if match and plate_size and (img.shape[1], img.shape[0]) != plate_size:
            out_rgb = cb_io.resize(out_rgb, plate_size[0], plate_size[1])
            a = cb_io.resize(a, plate_size[0], plate_size[1])
        if comp and (out_rgb.shape[1], out_rgb.shape[0]) == plate_size:
            m = soften(grow(mask_channel(cb_io.read_cbf(nearest_input(job, "mask", num, frames)), plate_size),
                            mask_grow), feather)[..., None]
            out_rgb = cb_io.read_cbf(plate_path(job, num))[..., :3] * (1.0 - m) + out_rgb * m
        if matte:
            if float(a.min()) > 0.999:
                a = out_rgb[..., 0:1].copy()   # matte came back as grey RGB: put it in the alpha too
        elif num in alphas and alphas[num].shape == out_rgb.shape[:2]:
            a = alphas[num][..., None]   # keep the plate alpha on colour / data results
        out = np.concatenate([out_rgb, a], axis=2).astype(np.float32)
        size = (out.shape[1], out.shape[0])
        cb_io.write_cbf(job.path(CACHE, "result.%04d.cbf" % num), out)
        keep = [(k, v) for k, v in attrs.items() if k in ("prompt", "workflow", "comfybridge")]
        cb_io.write_exr(job.path("result.%04d.exr" % num), out, half=not is_data, attrs=keep)
    nums = sorted(results)
    cb_io.write_json(job.path("done.json"), {"frames": nums, "width": size[0], "height": size[1],
                                             "data": is_data, "seconds": round(time.time() - t0, 1)})
    for f in frames:   # the input dumps are only needed to send (~33 MB a frame at UHD)
        for path in (plate_path(job, f), input_path(job, "mask", f), input_path(job, "aux", f)):
            try:
                os.remove(path)
            except OSError:
                pass
    job.status("done", "%s: %d frame(s) %d-%d, %dx%d, %.0f s" % (
        os.path.basename(job.dir), len(nums), nums[0], nums[-1], size[0], size[1], time.time() - t0))


def cmd_run(args):
    job = Job(args.jobdir)
    print("ComfyBridge for Resolve %s - job %s" % (VERSION, args.jobdir))
    ok = False
    try:
        run(job)
        ok = True
        print("\nDone. In Resolve, press 'load result' on the ComfyBridge node.")
    except KeyboardInterrupt:
        job.status("cancelled", "Cancelled by the user.")
        ok = job.cancelled()   # cancelled from the node: close the window like a finished job
    except ComfyError as e:
        job.status("error", str(e))
    except Exception as e:
        job.log(traceback.format_exc())
        job.status("error", "%s: %s" % (type(e).__name__, e))
    finally:
        job.log_f.close()
    if not args.no_wait:
        if ok:
            time.sleep(4)
        else:
            try:
                input("\nPress Enter to close this window.")
            except (EOFError, KeyboardInterrupt):
                pass
    return 0 if ok else 1


# ---- models: download the files a workflow needs (in a console window) -------
SETTINGS = os.path.join(os.path.expanduser("~"), ".nuke", "comfy_bridge_settings.json")   # shared with Nuke


def read_settings():
    try:
        with open(SETTINGS, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_setting(key, value):
    s = read_settings()
    s[key] = value
    try:
        os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
    except OSError as e:
        print("could not save the models folder in %s: %s" % (SETTINGS, e))


def guess_models_dir(client):
    """ComfyUI's own models folder: the setting shared with Nuke, else ask the (local) server."""
    d = os.environ.get("COMFY_BRIDGE_MODELS") or read_settings().get("models_dir") or ""
    if d and os.path.isdir(d):
        return d
    try:
        paths = client._get_json("/internal/folder_paths")
        for p in paths.get("checkpoints") or []:
            p = p[0] if isinstance(p, list) else p
            if os.path.basename(os.path.normpath(p)) == "checkpoints" and os.path.isdir(p):
                return os.path.dirname(os.path.normpath(p))
    except Exception:
        pass
    return ""


def ask(prompt, default=""):
    try:
        a = input(prompt).strip().strip('"')
    except EOFError:
        return default
    return a or default


def cmd_models(args):
    client = ComfyClient(server_of(args.server), timeout=10)
    if client.cloud:
        print("On Comfy Cloud the models are on the server: nothing to download.")
        return 0
    client.check()
    wf, meta = load_workflow(find_workflow(args.workflow))
    print("Workflow: %s\nServer: %s\n" % (meta.get("name") or os.path.basename(args.workflow), client.label))
    req = cb_models.required_models(wf, meta)
    present, missing, unknown = cb_models.check_models(req, client.list_models)
    if not req:
        print("This workflow loads no model files (or downloads them itself).")
        return 0
    if unknown and not missing:
        print("This ComfyUI can't list its models: can't tell what is missing.")
        return 0
    if not missing:
        print("All %d model(s) of this workflow are already in ComfyUI." % len(req))
        return 0
    auto = [m for m in missing if m.get("url")]
    manual = [m for m in missing if not m.get("url")]
    print("%d of %d model(s) missing." % (len(missing), len(req)))
    if auto:
        print("\nCan be downloaded:")
    for m in auto:
        print("  %s/%s" % (m["folder"], m["file"]))
    if manual:
        print("\nNo download link known (download by hand into ComfyUI's models folder):")
        for m in manual:
            print("  %s/%s\n      %s" % (m["folder"], m["file"], m.get("page") or "search the file name"))
    if not auto:
        return 0
    lic = sorted(set(m.get("licence", "") for m in auto if m.get("licence")))
    if lic:
        named = [x for x in lic if x.lower() != "check model card"]
        if named:
            print("\nLicences: %s. Check them before paid work." % ", ".join(named))
        if len(named) < len(lic):
            print("\nCheck the licence on the model page before paid work.")
    host = client.label.lower()
    if not any(h in host for h in ("127.0.0.1", "localhost")):
        print("\nComfyUI runs on another machine (%s): the folder must be that machine's models folder."
              % client.label)
    root = guess_models_dir(client)
    while True:
        root = ask("\nComfyUI models folder (the one with diffusion_models, vae, loras...)\n[%s]: " % root, root)
        if root and os.path.isdir(root):
            break
        print("folder not found: %r" % root)
        root = ""
    if ask("\nDownload %d file(s) to %s? [y/N]: " % (len(auto), root), "n").lower() not in ("y", "yes", "s", "si"):
        print("Nothing downloaded.")
        return 0
    save_setting("models_dir", root.replace("\\", "/"))
    done, failed = [], []
    for i, m in enumerate(auto):
        dest = os.path.join(root, m["folder"], m["file"])
        label = "%s (%d/%d)" % (m["file"], i + 1, len(auto))
        print("\n" + label)

        def progress(got, total):
            if total:
                sys.stdout.write("\r  %.2f / %.2f GB  %3d%%   " % (got / 1e9, total / 1e9, 100.0 * got / total))
            else:
                sys.stdout.write("\r  %.2f GB   " % (got / 1e9))
            sys.stdout.flush()
        try:
            cb_models.download(m["url"], dest, progress)
            print("\r  done%s" % (" " * 30))
            done.append(m["file"])
        except KeyboardInterrupt:
            print("\n  cancelled: it resumes next time")
            failed.append(m["file"] + ": cancelled")
            break
        except Exception as e:
            print("\n  failed: %s" % e)
            failed.append("%s: %s" % (m["file"], e))
    print("\nDownloaded: %d. %s" % (len(done), ("Not downloaded: " + "; ".join(failed)) if failed else ""))
    if done:
        print("In Resolve, press 'load workflow' again so the model lists update.")
    return 0 if not failed else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cb_helper")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("index")
    p.add_argument("--out", required=True)
    p = sub.add_parser("describe")
    p.add_argument("--workflow", required=True)
    p.add_argument("--server", default="")
    p.add_argument("--out", required=True)
    p = sub.add_parser("recall")
    p.add_argument("--path", required=True)
    p.add_argument("--server", default="")
    p.add_argument("--out", required=True)
    p = sub.add_parser("test")
    p.add_argument("--server", default="")
    p.add_argument("--out", required=True)
    p = sub.add_parser("run")
    p.add_argument("jobdir")
    p.add_argument("--no-wait", action="store_true")
    p = sub.add_parser("models")
    p.add_argument("--workflow", required=True)
    p.add_argument("--server", default="")
    p.add_argument("--no-wait", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        return cmd_run(args)
    if args.cmd == "models":
        try:
            rc = cmd_models(args)
        except KeyboardInterrupt:
            rc = 1
        except Exception as e:
            print("\nerror: %s" % e)
            rc = 1
        if not args.no_wait:
            ask("\nPress Enter to close this window.")
        return rc
    try:
        {"index": cmd_index, "describe": cmd_describe, "test": cmd_test, "recall": cmd_recall}[args.cmd](args)
    except Exception as e:
        out = getattr(args, "out", None)
        if out:
            write_lines(out, [("error", str(e).split("\n")[0])])
        print("error: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
