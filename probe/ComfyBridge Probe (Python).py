# ComfyBridge probe, Workspace > Scripts > Comp (Python). Only checks whether Resolve runs Python
# scripts at all in this edition/version (Free 21.1+ reportedly removed Python scripting).
# Log: %TEMP%\comfybridge_probe\probe_py.log
import os
import sys
import time

d = os.path.join(os.environ.get("TEMP", "/tmp"), "comfybridge_probe")
os.makedirs(d, exist_ok=True)
lines = ["==== script probe (Python) " + time.ctime(), "python " + sys.version, "exe " + sys.executable]
for name in ("comp", "fusion", "resolve", "bmd"):
    lines.append("%s = %r" % (name, globals().get(name)))
try:
    import urllib.request
    r = urllib.request.urlopen("http://127.0.0.1:8188/system_stats", timeout=3).read()[:120]
    lines.append("urllib ComfyUI: %r" % r)
except Exception as e:
    lines.append("urllib ComfyUI: ERROR %s" % e)
with open(os.path.join(d, "probe_py.log"), "w") as f:
    f.write("\n".join(lines) + "\n")
print("\n".join("[CB probe py] " + l for l in lines))
