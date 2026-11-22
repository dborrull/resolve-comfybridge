"""Install ComfyBridge for Resolve into the user's Fusion Fuses folder.

    python tools/install.py            compare (what would change)
    python tools/install.py --apply    copy

Copies resolve/ComfyBridge.fuse and resolve/ComfyBridge/ (helper + comfybridge package)
to %APPDATA%/Blackmagic Design/DaVinci Resolve/Support/Fusion/Fuses/, and writes
ComfyBridge/python.txt with the Python that runs this script (it needs numpy and Pillow).
Without a Nuke library (~/.nuke/comfy_bridge_workflows) or COMFY_BRIDGE_WORKFLOWS, it also adds
the bundled workflows/ to Documents/ComfyBridge/workflows (files already there are kept).
Resolve must be restarted to load a changed .fuse (Inspector > Reload is not reliable).
"""
import filecmp
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "resolve")


def fuses_dir():
    if sys.platform == "win32":
        return os.path.join(os.environ["APPDATA"], "Blackmagic Design", "DaVinci Resolve", "Support", "Fusion", "Fuses")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Fuses")
    return os.path.expanduser("~/.local/share/DaVinciResolve/Fusion/Fuses")


def files():
    yield os.path.join(SRC, "ComfyBridge.fuse"), "ComfyBridge.fuse"
    base = os.path.join(SRC, "ComfyBridge")
    for d, dirs, fs in os.walk(base):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        for f in fs:
            if f.endswith((".pyc", ".part")):
                continue
            p = os.path.join(d, f)
            yield p, os.path.join("ComfyBridge", os.path.relpath(p, base))


def library():
    """(folder, ours): the library the helper uses (same order as cb_helper.library_dir).
    ours: it is the Resolve one, where this installer may add the bundled workflows."""
    env = os.environ.get("COMFY_BRIDGE_WORKFLOWS")
    if env:
        return env, False
    nuke = os.path.join(os.path.expanduser("~"), ".nuke", "comfy_bridge_workflows")
    if os.path.isdir(nuke):
        return nuke, False
    return os.path.join(os.path.expanduser("~"), "Documents", "ComfyBridge", "workflows"), True


def workflows(apply):
    """Copy the bundled workflows/ into the Resolve library, without replacing any file there."""
    lib, ours = library()
    src = os.path.join(ROOT, "workflows")
    if not ours:
        print("workflow library: %s (shared with Nuke or set by COMFY_BRIDGE_WORKFLOWS; left as it is)" % lib)
        return 0
    n = 0
    for f in sorted(os.listdir(src)) if os.path.isdir(src) else []:
        out = os.path.join(lib, f)
        if not f.endswith(".json") or os.path.exists(out):
            continue
        n += 1
        print(("add   " if apply else "would add   ") + "workflow " + f)
        if apply:
            os.makedirs(lib, exist_ok=True)
            shutil.copy2(os.path.join(src, f), out)
    print("workflow library: " + lib)
    return n


def main():
    apply = "--apply" in sys.argv
    try:
        import numpy  # noqa: F401
        import PIL  # noqa: F401
    except ImportError as e:
        print("This Python lacks %s: pip install numpy pillow" % e.name)
        return 1
    dst = fuses_dir()
    changed = 0
    for src, rel in files():
        out = os.path.join(dst, rel)
        if os.path.exists(out) and filecmp.cmp(src, out, shallow=False):
            continue
        changed += 1
        print(("copy  " if apply else "would copy  ") + rel)
        if apply:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(src, out)
    py = os.path.join(dst, "ComfyBridge", "python.txt")
    want = sys.executable
    have = open(py, encoding="utf-8").read().strip() if os.path.exists(py) else None
    if have != want:
        changed += 1
        print(("write " if apply else "would write ") + "ComfyBridge/python.txt = " + want)
        if apply:
            os.makedirs(os.path.dirname(py), exist_ok=True)
            with open(py, "w", encoding="utf-8") as f:
                f.write(want + "\n")
    changed += workflows(apply)
    print("%d change(s)%s. %s" % (changed, "" if apply else " (dry run, use --apply)",
                                   "Restart Resolve to load the Fuse." if changed and apply else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
