#!/usr/bin/env python3
"""Initial-load detection and per-part sizes (scripts/web_health.py collect)."""
import gzip
import json
import os
import random
import subprocess
import sys
import tempfile

HEALTH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "web_health.py")


def blob(path, n):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    rnd = random.Random(n)
    open(path, "wb").write(bytes(rnd.getrandbits(8) for _ in range(n)))  # incompressible


def collect(d, cfg):
    cp = os.path.join(d, "..", os.path.basename(d) + ".cfg.json")
    json.dump(cfg, open(cp, "w"))
    r = subprocess.run([sys.executable, HEALTH, "collect", "--bundle", d, "--bundle-parts", cp],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return {p["name"]: p for p in json.loads(r.stdout)["metrics"]["bundle"]["parts"]}


def main():
    root = tempfile.mkdtemp()
    # Vite manifest: entry + static import + css are initial; the lazy chunk is not.
    d = os.path.join(root, "vite")
    blob(d + "/assets/index-a1.js", 3000)
    blob(d + "/assets/vendor-b2.js", 2000)
    blob(d + "/assets/index-a1.css", 1000)
    blob(d + "/assets/charts-c3.js", 5000)
    json.dump({"index.html": {"file": "assets/index-a1.js", "isEntry": True, "imports": ["_v"],
                              "css": ["assets/index-a1.css"], "dynamicImports": ["src/charts.js"]},
               "_v": {"file": "assets/vendor-b2.js"},
               "src/charts.js": {"file": "assets/charts-c3.js", "isDynamicEntry": True}},
              open(os.path.join(d, "manifest.json"), "w"))
    got = collect(d, {"initial": {"max_kb": 10}, "chunks": {"charts*": 4}})
    assert got["initial"]["files"] == 3 and 5.5 < got["initial"]["gzip_kb"] < 6.5, got
    assert got["charts*"]["files"] == 1 and 4.5 < got["charts*"]["gzip_kb"] < 5.2, got
    assert got["charts*"]["max_kb"] == 4.0, got

    # No manifest: index.html tags (script, stylesheet, modulepreload).
    d = os.path.join(root, "html")
    blob(d + "/a.js", 2048)
    blob(d + "/b.css", 1024)
    blob(d + "/lazy.js", 4096)
    open(d + "/index.html", "w").write(
        '<link rel="stylesheet" href="/b.css"><script type="module" src="/a.js"></script>')
    got = collect(d, {"initial": 5})
    assert got["initial"]["files"] == 2 and 2.9 < got["initial"]["gzip_kb"] < 3.3, got

    # esbuild metafile: entry + static import; the dynamic import is not initial.
    d = os.path.join(root, "esb")
    blob(d + "/out/main.js", 3000)
    blob(d + "/out/shared.js", 2000)
    blob(d + "/out/lazy.js", 4000)
    json.dump({"outputs": {
        "out/main.js": {"entryPoint": "src/main.js", "imports": [
            {"path": "out/shared.js", "kind": "import-statement"},
            {"path": "out/lazy.js", "kind": "dynamic-import"}]},
        "out/shared.js": {"imports": []}, "out/lazy.js": {"imports": []}},
        }, open(os.path.join(d, "metafile.json"), "w"))
    got = collect(d, {"initial": 9})
    assert got["initial"]["files"] == 2 and 4.5 < got["initial"]["gzip_kb"] < 5.2, got

    # A chunk pattern that matches nothing stops the run.
    cp = os.path.join(root, "c0.json")
    json.dump({"chunks": {"nope*": 5}}, open(cp, "w"))
    r = subprocess.run([sys.executable, HEALTH, "collect", "--bundle", d, "--bundle-parts", cp],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "nope*" in r.stderr, r

    # Nothing to find the initial load from: the run stops, it does not pass quietly.
    d = os.path.join(root, "none")
    blob(d + "/a.js", 100)
    cp = os.path.join(root, "c.json")
    json.dump({"initial": 5}, open(cp, "w"))
    r = subprocess.run([sys.executable, HEALTH, "collect", "--bundle", d, "--bundle-parts", cp],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "initial load" in r.stderr, r
    print("bundle parts: ok")


main()
