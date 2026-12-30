#!/usr/bin/env python3
"""Health numbers of a web project: collect them, compare with main.

  web_health.py collect [--eslint eslint.json] [--tsc tsc.txt ...] [--html html.json]
                        [--links links.json] [--bundle DIR --bundle-max-kb N]
                        [--lhci .lighthouseci] [--audit audit.json ...]
                        [--tests tests.txt --tests-exit N] [--data data.json]
                        [--modern modern.json] [--root .] > health.json
  web_health.py compare <base.json|-> <head.json> [--no-fail] > panel.md

Every metric is optional: the panel shows the ones that were collected.
`compare` with base "-" (no numbers from main yet) is the baseline: it shows
what is bad today and never fails.

Against main, the job fails ("never worse") when:
  - a lint, type, HTML or accessibility case is NEW (a case = file + rule +
    the text of its line; cases that already existed only warn);
  - a broken link, a personal-data finding or a high/critical vulnerability
    is new;
  - the bundle grew more than --bundle-growth-pct (default 10%);
  - a test failed or the number of passing tests went down.
Lighthouse scores move a few points between runs on the same code, so they
only warn: 🟡 below 90, or more than 5 points below main.

Performance budget (--budget, from budget.py: lab LCP, CLS, TBT, page and
JS weight per page, phone on a slow network):
  - an invalid web-budget.json (a looser limit with no exception, an expired
    exception) or a page Lighthouse could not measure always fails;
  - mode "absolute": any page over a limit fails, even on the first run and
    with --no-fail (the budget is the rule, not a comparison);
  - mode "baseline" (a site migrating to the budget): a page over a limit
    fails only when it is new or worse than on main beyond the noise margin
    (BUDGET_NOISE); the panel shows how far each page still is from the goal.

Database of a server (--server-queries, from server_queries.py; always a rule,
fails even on the first run and with --no-fail):
  - a list route whose number of queries grows from 3 to 30 rows (N+1);
  - a GET route with no 3-vs-30 test and no exemption (mode "baseline":
    tolerated if listed in the repository's baseline, which may not grow);
  - a full table scan or automatic index in EXPLAIN QUERY PLAN (missing
    index), outside the exempt tables and the baseline (may not grow);
  - a configuration error (counter differs from the kit's, the query header
    switched on in a wrangler config, the server did not answer).
A database query inside a loop (--query-loop) only warns.

Code smells (--smells, from tools/smells.mjs): an error thrown away around a
write and performance.now() mixed with Date.now(). Mode "warn" only shows
them; mode "gate" fails on a case main did not have (same file, rule and line
text), and the cases main already had only warn. The first run never fails.

Logs and request ids of a server (--observability, from
server_observability.py; always a rule, like the database checks):
  - a configuration error (helper not the kit's copy, server did not answer);
  - a route without x-request-id, one that does not echo a valid caller id or
    keeps an invalid one, a request without its JSON log line, a JSON log line
    without request_id, personal data in a log line;
  - console.* outside the log helper (mode "baseline": up to the
    repository's baseline, which may not grow against main).
An invalid slo.json (--slo, from slo.py validate) fails too.
"""
import argparse
import glob
import gzip
import json
import os
import re
import statistics
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_queries import sql_key  # noqa: E402

SEVERITIES = ["critical", "high", "moderate", "low"]
LH_CATEGORIES = [("performance", "Performance"), ("accessibility", "Accessibility"),
                 ("best-practices", "Best practices"), ("seo", "SEO")]


def rel(path, root):
    path = os.path.abspath(path) if os.path.isabs(path) else path
    return os.path.relpath(path, root) if os.path.isabs(path) else path


def line_text(path, line):
    try:
        return open(path, errors="replace").read().splitlines()[line - 1].strip()[:200]
    except (OSError, IndexError):
        return ""


# --- collect -----------------------------------------------------------------

def eslint_cases(path, root):
    raw = open(path).read().strip()
    cases = []
    for f in json.loads(raw) if raw else []:
        for m in f["messages"]:
            line = m.get("line") or 0
            rule = m.get("ruleId") or "parse-error"
            text = "" if rule == "max-lines" else line_text(f["filePath"], line)
            cases.append({"file": rel(f["filePath"], root), "rule": rule, "line": line,
                          "text": text, "level": "error" if m["severity"] == 2 else "warning"})
    return cases


# knip's JSON report: one entry per file, one list per kind of finding.
KNIP_RULES = {"files": "unused-file", "dependencies": "unused-dependency",
              "devDependencies": "unused-dev-dependency", "optionalPeerDependencies": "unused-dependency",
              "exports": "unused-export", "types": "unused-type", "namespaceMembers": "unused-export",
              "enumMembers": "unused-enum-member", "duplicates": "duplicate-export",
              "unlisted": "unlisted-dependency", "binaries": "unlisted-binary", "unresolved": "unresolved-import",
              "catalog": "unused-catalog-entry", "catalogReferences": "unresolved-catalog-reference",
              "subpaths": "unused-subpath"}
KNIP_FIELDS = {"file", "owners"}


def knip_cases(path):
    """One case per finding; identity is (file, rule, name), so a line moving
    does not make an old finding new."""
    raw = open(path).read().strip()
    data = json.loads(raw) if raw else {}
    # A good run always writes {"issues": [...]}; anything else is a broken
    # run, never "no findings".
    if not isinstance(data, dict) or not isinstance(data.get("issues"), list):
        raise ValueError("no \"issues\" list (empty or not a knip JSON report)")
    cases = []
    for entry in data["issues"]:
        unknown = [k for k, v in entry.items() if k not in KNIP_RULES and k not in KNIP_FIELDS and v]
        if unknown:
            # A newer knip with a kind the kit does not know must not pass in silence.
            raise ValueError(f"unknown kind of finding {unknown} in {entry.get('file')}: update the kit")
        for kind, rule in KNIP_RULES.items():
            for item in entry.get(kind) or []:
                if isinstance(item, list):   # duplicates: a group of names
                    name = " = ".join(sorted(i.get("name", "") for i in item))
                    line = min((i.get("line") or 0) for i in item) if item else 0
                else:
                    name, line = item.get("name", ""), item.get("line") or 0
                    if item.get("namespace"):   # enum and namespace members: Enum.member
                        name = f"{item['namespace']}.{name}"
                cases.append({"file": entry.get("file", ""), "rule": rule, "line": line, "text": name})
    return cases


TSC_LINE = re.compile(r"^(.+?)\((\d+),\d+\): error (TS\d+): (.*)$")


def tsc_cases(paths, root):
    cases = []
    for path in paths:
        prefix = ""
        if ":" in path and not os.path.exists(path):
            prefix, path = path.split(":", 1)
        for ln in open(path, errors="replace"):
            m = TSC_LINE.match(ln.strip())
            if m:
                file = os.path.join(prefix, m.group(1)) if prefix else m.group(1)
                cases.append({"file": os.path.normpath(file), "rule": m.group(3),
                              "line": int(m.group(2)), "text": m.group(4)[:200]})
            elif re.search(r"error TS\d+", ln):
                cases.append({"file": "", "rule": "TS", "line": 0, "text": ln.strip()[:200]})
    return cases


def html_cases(path, root):
    raw = open(path).read().strip()
    cases = []
    for f in json.loads(raw) if raw else []:
        for m in f["messages"]:
            cases.append({"file": rel(f["filePath"], root), "rule": m.get("ruleId", ""),
                          "line": m.get("line", 0), "text": m.get("message", "")[:200]})
    return cases


def link_cases(path):
    raw = open(path).read().strip()
    data = json.loads(raw) if raw else {}
    out = []
    for link in data.get("links", []):
        if link.get("state") == "BROKEN":
            strip = lambda u: re.sub(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?", "", u or "")
            out.append({"file": strip(link.get("parent", "")), "rule": str(link.get("status", "")),
                        "line": 0, "text": strip(link.get("url", ""))})
    return out


def bundle_size(directory):
    total = gz = 0
    files = []
    for path in glob.glob(os.path.join(directory, "**", "*"), recursive=True):
        if os.path.isfile(path) and path.endswith((".js", ".mjs", ".css")):
            data = open(path, "rb").read()
            total += len(data)
            g = len(gzip.compress(data, 9))
            gz += g
            files.append((g, os.path.relpath(path, directory)))
    files.sort(reverse=True)
    return {"kb": round(total / 1024, 1), "gzip_kb": round(gz / 1024, 1),
            "largest": [{"file": f, "gzip_kb": round(g / 1024, 1)} for g, f in files[:5]]}


def _gz_kb(path):
    return len(gzip.compress(open(path, "rb").read(), 9)) / 1024


def initial_files(directory):
    """Files every visitor downloads on opening the site: the entry plus its static
    imports (Vite manifest or esbuild metafile), else the tags of index.html.
    Returns (set of paths relative to directory, source) or (None, "")."""
    for rel in (".vite/manifest.json", "manifest.json"):
        mp = os.path.join(directory, rel)
        if os.path.isfile(mp):
            man = json.load(open(mp))
            if not isinstance(man, dict) or not any(isinstance(v, dict) and "file" in v for v in man.values()):
                continue
            seen, out = set(), set()

            def walk(key):
                if key in seen or key not in man:
                    return
                seen.add(key)
                ent = man[key]
                out.add(ent["file"])
                out.update(ent.get("css", []))
                for imp in ent.get("imports", []):  # static only; dynamicImports are lazy
                    walk(imp)
            for key, ent in man.items():
                if ent.get("isEntry"):
                    walk(key)
            return out, "manifest"
    for rel in ("metafile.json", "meta.json"):
        mp = os.path.join(directory, rel)
        if os.path.isfile(mp):
            outputs = json.load(open(mp)).get("outputs")
            if not isinstance(outputs, dict):
                continue
            seen, out = set(), set()

            def walk(key):
                if key in seen or key not in outputs:
                    return
                seen.add(key)
                out.add(key)
                for imp in outputs[key].get("imports", []):
                    if imp.get("kind") == "import-statement":
                        walk(imp["path"])
            for key, ent in outputs.items():
                if ent.get("entryPoint"):
                    walk(key)
                    if ent.get("cssBundle"):
                        out.add(ent["cssBundle"])
            # metafile paths are relative to where esbuild ran: match by suffix later
            return out, "metafile"
    ip = os.path.join(directory, "index.html")
    if os.path.isfile(ip):
        html = open(ip, errors="replace").read()
        out = set()
        for tag in re.findall(r"<(?:script|link)\b[^>]*>", html, re.I):
            m = re.search(r"(?:src|href)=[\"']([^\"'#?]+)", tag)
            if not m or m.group(1).startswith(("http:", "https:", "//", "data:")):
                continue
            if "<script" in tag.lower() or re.search(r"rel=[\"'](?:stylesheet|modulepreload)", tag, re.I):
                out.add(os.path.normpath(m.group(1).lstrip("/")))
        return out, "html"
    return None, ""


def bundle_parts(directory, config_path):
    """Budgets per part: the initial load and named chunks, each gzip with its own
    limit. config: {"initial": {"max_kb": N}, "chunks": {"name*": N | {"max_kb": N}}}."""
    import fnmatch
    cfg = json.load(open(config_path))
    files = {}
    for path in glob.glob(os.path.join(directory, "**", "*"), recursive=True):
        if os.path.isfile(path) and path.endswith((".js", ".mjs", ".css")):
            files[os.path.relpath(path, directory)] = _gz_kb(path)
    parts = []

    def limit(v):
        return float(v.get("max_kb", 0)) if isinstance(v, dict) else float(v or 0)
    if "initial" in cfg:
        init, source = initial_files(directory)
        if init is None:
            raise SystemExit("bundle parts: cannot find the initial load (no Vite manifest, esbuild metafile or index.html in %s)" % directory)
        names = {f for f in files if f in init or any(i.endswith("/" + f) or i == f for i in init)}
        if not names:
            raise SystemExit("bundle parts: the initial load (%s) matches no .js/.css file in %s" % (source, directory))
        parts.append({"name": "initial", "gzip_kb": round(sum(files[f] for f in names), 1),
                      "max_kb": limit(cfg["initial"]), "files": len(names)})
    for pattern, v in (cfg.get("chunks") or {}).items():
        hit = [f for f in files if fnmatch.fnmatch(os.path.basename(f), pattern)]
        if not hit:  # a typo or a renamed chunk would leave the part unprotected
            raise SystemExit("bundle parts: the chunk pattern %r matches no .js/.css file in %s" % (pattern, directory))
        parts.append({"name": pattern, "gzip_kb": round(sum(files[f] for f in hit), 1),
                      "max_kb": limit(v), "files": len(hit)})
    return parts


def lighthouse(directory, wanted):
    """Median score per category over the runs, per URL, and axe results
    (Lighthouse's accessibility audits are axe-core rules)."""
    runs = {}
    axe = {}
    for path in sorted(glob.glob(os.path.join(directory, "lhr-*.json"))):
        lhr = json.load(open(path))
        url = lhr.get("requestedUrl") or lhr.get("finalUrl", "")
        page = re.sub(r"^https?://[^/]+", "", url) or "/"
        cats = {k: round((v.get("score") or 0) * 100) for k, v in lhr.get("categories", {}).items()}
        runs.setdefault(page, []).append(cats)
        refs = lhr.get("categories", {}).get("accessibility", {}).get("auditRefs", [])
        for ref in refs:
            audit = lhr["audits"].get(ref["id"], {})
            if audit.get("score") == 0 and audit.get("scoreDisplayMode") == "binary":
                items = (audit.get("details") or {}).get("items") or []
                key = (page, ref["id"])
                axe[key] = max(axe.get(key, 0), len(items) or 1)
    pages = {}
    for page, cats in runs.items():
        pages[page] = {k: int(statistics.median(c.get(k, 0) for c in cats)) for k, _ in LH_CATEGORIES
                       if k in wanted}
    cases = [{"file": p, "rule": r, "line": 0, "text": "", "value": n} for (p, r), n in sorted(axe.items())]
    return pages, cases


def legacy_cases(path, prefix):
    """modern-web-guidance legacy-scan --json: places where a native browser
    feature replaces old code (e.g. el.replaceChildren() for innerHTML = "")."""
    raw = open(path).read().strip()
    data = json.loads(raw) if raw else {}
    cases = []
    for guide in data.get("guides", []):
        for rule in guide.get("rules", []):
            for f in rule.get("findings", []):
                cases.append({"file": os.path.normpath(os.path.join(prefix, f.get("file", ""))),
                              "rule": rule.get("ruleId", ""), "line": f.get("line", 0),
                              "text": (f.get("lineContent") or "").strip()[:200]})
    return cases


def audit_counts(paths):
    counts = Counter()
    packages = {}
    for path in paths:
        prefix = ""
        if ":" in path and not os.path.exists(path):
            prefix, path = path.split(":", 1)
        raw = open(path).read().strip()
        data = json.loads(raw) if raw else {}
        vulns = data.get("metadata", {}).get("vulnerabilities", {})
        for sev in SEVERITIES:
            counts[sev] += int(vulns.get(sev, 0))
        for name, v in (data.get("vulnerabilities") or {}).items():
            packages[f"{prefix}:{name}" if prefix else name] = v.get("severity", "")
    return {s: counts[s] for s in SEVERITIES}, packages


def test_counts(path, exit_code, pass_re, fail_re):
    text = open(path, errors="replace").read()
    passed = len(re.findall(pass_re, text, re.M))
    failed = len(re.findall(fail_re, text, re.M))
    return {"passed": passed, "failed": failed, "exit": exit_code}


def collect(a):
    """Every metric the caller collected, in one JSON."""
    root = os.path.abspath(a.root)
    out = {"kit": 1, "metrics": {}}
    m = out["metrics"]
    if a.eslint:
        m["eslint"] = eslint_cases(a.eslint, root)
        out["lint_scope"] = dict(LINT_SCOPE)
        if a.typed_files:
            raw = open(a.typed_files).read().strip()
            out["lint_scope"]["typed_files"] = json.loads(raw) if raw else []
            eraw = open(a.eslint).read().strip()
            out["lint_scope"]["linted_files"] = sorted(rel(f["filePath"], root) for f in (json.loads(eraw) if eraw else []))
    if a.tsc:
        m["tsc"] = tsc_cases(a.tsc, root)
    if a.html:
        m["html"] = html_cases(a.html, root)
    if a.links:
        m["links"] = link_cases(a.links)
    if a.bundle:
        m["bundle"] = bundle_size(a.bundle)
        m["bundle"]["max_kb"] = a.bundle_max_kb
        if a.bundle_parts:
            m["bundle"]["parts"] = bundle_parts(a.bundle, a.bundle_parts)
    if a.lhci and glob.glob(os.path.join(a.lhci, "lhr-*.json")):
        m["lighthouse"], m["axe"] = lighthouse(a.lhci, a.lh_categories.split())
    if a.audit:
        m["audit"], m["audit_packages"] = audit_counts(a.audit)
    if a.tests:
        m["tests"] = test_counts(a.tests, a.tests_exit, a.pass_regex, a.fail_regex)
    if a.data:
        m["data"] = [{"file": f["file"], "rule": f["kind"], "line": f["line"], "text": f["hash"],
                      "masked": f.get("masked", "")} for f in json.load(open(a.data))]
    if a.modern:
        m["modern"] = eslint_cases(a.modern, root)
    if a.budget:
        m["budget"] = json.load(open(a.budget))
    if a.server_queries:
        m["server_queries"] = json.load(open(a.server_queries))
    if a.query_loop:
        m["query_loop"] = json.load(open(a.query_loop))
    if a.timeouts:
        m["timeouts"] = json.load(open(a.timeouts))
    if a.smells:
        # tools/smells.mjs: one list of cases, split by rule into one metric each.
        m["swallowed_error"], m["mixed_clock"] = [], []
        for c in json.load(open(a.smells)):
            m["swallowed_error" if c["rule"] == "swallowed-error" else "mixed_clock"].append(c)
        m["smells_meta"] = {"mode": a.smells_mode}
    if a.knip:
        try:
            m["knip"] = knip_cases(a.knip)
            m["knip_meta"] = {"mode": a.knip_mode, "errors": []}
        except (ValueError, OSError) as e:
            m["knip_meta"] = {"mode": a.knip_mode, "errors": [f"knip report unreadable: {e}"]}
    if a.duplication:
        m["duplication"] = json.load(open(a.duplication))
    if a.site_rules:
        r = json.load(open(a.site_rules))
        m["site_rules"] = {"mode": r["mode"], "errors": r["errors"], "excepted": len(r.get("excepted", [])),
                           "notes": r.get("notes", [])}
        for k in SITE_RULES:
            m[k] = r[k]
    if a.auth:
        m["auth"] = json.load(open(a.auth))
    if a.observability:
        m["observability"] = json.load(open(a.observability))
    if a.slo:
        m["slo"] = json.load(open(a.slo))
    for item in a.legacy or []:
        prefix, path = item.split(":", 1) if ":" in item and not os.path.exists(item) else (".", item)
        m.setdefault("modern", []).extend(legacy_cases(path, prefix))
    print(json.dumps(out, ensure_ascii=False))
    return 0


# --- compare -----------------------------------------------------------------

# What the kit's lint config covers in this version. Saved with the numbers, so
# a later run can tell a case main could not have seen (its rule did not run
# on main, or its file kind was not linted) from a case that is really new.
LINT_SCOPE = {"rules": ["@typescript-eslint/no-floating-promises", "@typescript-eslint/no-misused-promises",
                        "@typescript-eslint/await-thenable"],
              "extensions": [".mts", ".cts"]}


def unmeasured(case, base_scope):
    """True when main's numbers were taken by a kit that did not run this case's rule
    (or did not lint its kind of file): the case is baseline, not new."""
    scope = base_scope or {}
    if case["rule"] in LINT_SCOPE["rules"]:
        if case["rule"] not in scope.get("rules", []):
            return True
        # Main's typed files are known: a case in a file main linted but did not
        # type (the repository adopted or widened its tsconfig since) is baseline
        # too. A file main did not have at all is new code: its cases count.
        if ("typed_files" in scope and case["file"] not in scope["typed_files"]
                and case["file"] in scope.get("linted_files", [])):
            return True
    ext = os.path.splitext(case["file"])[1]
    return ext in LINT_SCOPE["extensions"] and ext not in scope.get("extensions", [])


def key(c):
    return (c["file"], c["rule"], c["text"])


def new_cases(base, head):
    """Head cases beyond what main had (same key counted as a multiset)."""
    left = Counter(key(c) for c in base)
    new = []
    for c in head:
        k = key(c)
        if left[k] > 0:
            left[k] -= 1
        else:
            new.append(c)
    return new


def dot(ok, warn=False):
    return "🔴" if not ok else ("🟡" if warn else "🟢")


def bar(fraction, width=10):
    full = max(0, min(width, round(fraction * width)))
    return "`" + "▓" * full + "░" * (width - full) + "`"


# Panel language: English by default; --lang pt reads the Portuguese texts
# from panel_pt.json (same keys as the English texts in this file).
PT = {}
LANG = "en"


SITE_NOTE = ('{folder} looks like build output ({hits} of {total} names carry a hash) but is not declared: '
             'add "{folder}" to "cache": {{"hashed_dirs": [...]}} so its cache is checked')


def T(text):
    return PT.get(text, text) if LANG == "pt" else text


def num(x, decimals=0):
    text = f"{x:.{decimals}f}"
    return text.replace(".", ",") if LANG == "pt" else text


def arrow(diff, decimals=0, higher_is_better=True):
    if round(diff, decimals) == 0:
        return "="
    better = (diff > 0) == higher_is_better
    return f"{'↑' if better else '↓'} {'+' if diff > 0 else '−'}{num(abs(diff), decimals)}"


CASE_METRICS = [("eslint", "Lint (ESLint)"), ("tsc", "Types (strict tsc)"),
                ("html", "Valid HTML"), ("links", "Broken links"), ("axe", "Accessibility (axe)"),
                ("data", "Personal data or secret in the repository"),
                ("modern", "Modern web: old code with a native replacement (warning only)"),
                ("query_loop", "Database query inside a loop (warning only)"),
                ("cache", "Cache headers"), ("fonts", "Fonts"), ("images", "Images"),
                ("knip", "Unused code and dependencies (knip)"),
                ("timeouts", "Short test time limit (warning only)"),
                ("swallowed_error", "Error thrown away around a write"),
                ("mixed_clock", "performance.now() mixed with Date.now()")]
SITE_RULES = ("cache", "fonts", "images")
WARN_ONLY = {"modern", "query_loop", "timeouts"}
# Code smells: only new cases fail, and only with smells mode "gate"; "warn" never fails.
SMELLS = {"swallowed_error", "mixed_clock"}
SERVER_LABELS = {"config": "Database check: configuration",
                 "n1": "Database queries per list (3 vs 30 rows)",
                 "uncovered": "List routes without the 3-vs-30 test",
                 "scans": "Missing index (full table scan)",
                 "unpaged": "List routes without pagination",
                 "fetch": "External call without a time limit"}
OBS_LABELS = {"config": "Logs check: configuration",
              "ids": "Request id and JSON log per request",
              "console": "console.* outside the log helper"}


# Lab numbers move a little between runs of the same code; in baseline mode a
# page over its limit fails only when it got worse than main beyond this.
BUDGET_NOISE = {"lcp_ms": (0.10, 100), "tbt_ms": (0.10, 50), "cls": (0, 0.01),
                "page_kb": (0.02, 2), "js_kb": (0.02, 1)}
BUDGET_LABELS = {"lcp_ms": "LCP (lab)", "cls": "CLS (lab)", "tbt_ms": "TBT (lab, stand-in for INP)",
                 "page_kb": "Page weight (transferred)", "js_kb": "JavaScript (transferred)"}


def fmt_budget(name, v):
    if name == "cls":
        return num(v, 3)
    if name.endswith("_ms"):
        return f"{num(v / 1000, 2)} s"
    return f"{num(v, 0)} kB"


def worse(name, now, before):
    rel_tol, abs_tol = BUDGET_NOISE[name]
    return now > before + max(before * rel_tol, abs_tol)


def budget_rows(b, bb, first, row, details):
    """Panel rows of the performance budget. Returns (hard, soft): hard fails
    even with --no-fail (config errors; in absolute mode, any page over a
    limit); soft is baseline mode's "worse than main", which --no-fail turns
    off like the other comparisons."""
    hard, soft = [], []
    absolute = b.get("mode") == "absolute"
    # Main without budget numbers (the PR that turns the budget on) is a
    # baseline for it, like any check main did not have yet.
    first = first or bb is None
    base_pages = (bb or {}).get("pages") or {}
    if b.get("errors"):
        row(False, True, T("Performance budget: configuration"), str(len(b["errors"])), T("none"), "—")
        hard.append("budget configuration")
        details += [f"<details open><summary>{T('Performance budget: configuration')}</summary>", ""]
        details += [f"- {e}" for e in b["errors"]] + ["", "</details>", ""]
    pages = b.get("pages") or {}
    over_any = False
    table = []
    for name, label in BUDGET_LABELS.items():
        vals = {p: r[name] for p, r in pages.items() if name in r}
        if not vals:
            continue
        frac = {p: v["value"] / v["limit"] if v["limit"] else (0 if v["value"] == 0 else 9) for p, v in vals.items()}
        worst_page = max(frac, key=frac.get)
        w = vals[worst_page]
        bad, regressed = [], []
        for p, v in vals.items():
            if v["value"] <= v["limit"]:
                continue
            bad.append(p)
            prev = (base_pages.get(p) or {}).get(name)
            if absolute or (prev is None and not first) or (prev is not None and worse(name, v["value"], prev["value"])):
                regressed.append(p)
        over_any |= bool(bad)
        ok = not regressed
        prevs = [base_pages[p][name]["value"] for p in vals if name in (base_pages.get(p) or {})]
        if not prevs:
            vs = "—"
        elif name == "cls":
            vs = arrow(w["value"] - max(prevs), 3, higher_is_better=False)
        elif name.endswith("_ms"):
            vs = arrow((w["value"] - max(prevs)) / 1000, 2, higher_is_better=False)
        else:
            vs = arrow(w["value"] - max(prevs), 0, higher_is_better=False)
        lim = "≤ " + fmt_budget(name, w["limit"]) + (" " + T("(exception)") if w.get("exception") else "")
        row(ok, bool(bad), T(label) + " " + T("(worst page)"),
            f"{bar(min(frac[worst_page], 1))} {fmt_budget(name, w['value'])} `{worst_page}`", lim, vs)
        if not ok:
            (hard if absolute else soft).append(f"{T(label)}: {', '.join(regressed)}")
    for p, r in pages.items():
        cells = []
        for name in BUDGET_LABELS:
            if name in r:
                v = r[name]
                mark = "🔴" if v["value"] > v["limit"] else "🟢"
                cells.append(f"{mark} {fmt_budget(name, v['value'])} / {fmt_budget(name, v['limit'])}")
            else:
                cells.append("—")
        table.append(f"| `{p}` | " + " | ".join(cells) + " |")
    if table:
        mode = T("absolute") if absolute else T("baseline (migrating)")
        details += [f"<details><summary>{T('Performance budget per page')}: {mode}</summary>", "",
                    "| " + T("Page") + " | " + " | ".join(T(x) for x in BUDGET_LABELS.values()) + " |",
                    "|---" * (len(BUDGET_LABELS) + 1) + "|", *table, ""]
        if not absolute and not over_any and pages:
            details.append(T("Every page meets the budget: switch budget-mode to absolute."))
            details.append("")
        details += [T("Lab numbers: phone on a slow network (Lighthouse mobile, Slow 4G, 4x CPU), median of the runs."),
                    "", "</details>", ""]
    return hard, soft


def server_rows(s, bs, row, details):
    """Panel rows of the database checks. Returns the failures (all hard)."""
    hard = []
    bs = bs or {}
    if s["errors"]:
        row(False, True, T(SERVER_LABELS["config"]), str(len(s["errors"])), T("none"), "—")
        hard.append("database check configuration")
        details += [f"<details open><summary>{T(SERVER_LABELS['config'])}</summary>", ""]
        details += [f"- {e}" for e in s["errors"]] + ["", "</details>", ""]
    if s["routes"]:
        bad = [r for r in s["routes"] if not r["ok"]]
        worst = max(s["routes"], key=lambda r: r["large"] - r["small"])
        now = f"{len(s['routes']) - len(bad)}/{len(s['routes'])} " + T("constant")
        if bad:
            now += f"; `{worst['route']}` {worst['small']}→{worst['large']}"
        row(not bad, False, T(SERVER_LABELS["n1"]), now, T("same number of queries"), "—")
        if bad:
            hard.append("N+1 queries")
        details += [f"<details{' open' if bad else ''}><summary>{T(SERVER_LABELS['n1'])}</summary>", "",
                    T("| Route | 3 rows | 30 rows |"), "|---|---|---|"]
        details += [f"| {'🔴' if not r['ok'] else '🟢'} `{r['route']}` | {r['small']} | {r['large']} |" for r in s["routes"]]
        details += ["", "</details>", ""]

    def ident(item):
        if "file" in item:
            return (item["file"], item["text"])
        if "table" in item:
            # Matched the way the check matches them, so a new inline value is
            # not read as a baseline that grew.
            return (item["table"], sql_key(item.get("sql", "")))
        return item.get("route")

    def measured_on_main(name):
        # A check main never ran (no migrations or source then) has no numbers
        # to compare: its first run is a first measure, not a growing baseline.
        kind = name.replace("baseline_", "")
        m = bs.get("measured")
        if m is not None:
            return bool(m.get(kind))
        # Main from before "measured" (kit 1.9/1.10): it ran the route counts,
        # and the index check when it had migrations; pagination and fetch
        # did not exist yet, so their first run is a first measure.
        if kind == "scans":
            return bool(bs.get("indexes"))
        return kind == "routes"

    def tolerated(name, label, items, base_items, fmt):
        # A baseline item main did not have = the baseline grew. Counted per
        # item, so swapping one item for another, or a second identical one,
        # counts too, not only the size.
        compare = bool(bs) and measured_on_main(name)
        # Main ran an older index rule, which found less: first measure again.
        if name == "baseline_scans" and bs.get("scan_rules", 1) < s.get("scan_rules", 1):
            compare = False
        before = Counter(ident(i) for i in bs.get(name, []))
        if name == "baseline_unpaged":
            # A route main already had in its baseline without the 3-vs-30 test
            # that now gets the test is an old route, not a new unpaged one.
            before.update(ident(i) for i in bs.get("baseline_routes", []))
        grew = False
        for i in base_items:
            if before[ident(i)] > 0:
                before[ident(i)] -= 1
            else:
                grew = compare
        vs = "—" if not compare else arrow(len(base_items) - len(bs.get(name, [])), higher_is_better=False)
        ok = not items and not grew
        now = str(len(items))
        if base_items:
            now += " (" + T("{n} in the baseline").format(n=len(base_items)) + ")"
        late = sum(1 for i in base_items if i.get("overdue"))
        if late:
            now += "; " + T("{n} overdue").format(n=late)
            print(f"::warning::{label}: {late} baseline entries past their deadline", file=sys.stderr)
        row(ok, bool(base_items), T(label), now, T("none; baseline never grows"), vs)
        if not ok:
            hard.append(label)
        if items or base_items:
            details.extend([f"<details{' open' if items else ''}><summary>{T(label)}</summary>", ""])
            details.extend(f"- 🔴 {fmt(i)}" for i in items)
            # Overdue first, so the cut at 40 never hides one.
            shown = sorted(base_items, key=lambda i: not i.get("overdue"))[:40]
            details.extend(f"- 🟡 {fmt(i)} ({T('baseline')})" for i in shown)
            details.extend(["", "</details>", ""])

    tolerated("baseline_routes", SERVER_LABELS["uncovered"], s["uncovered"], s["baseline_routes"],
              lambda r: f"`{r['route']}`" + (f" {r['where']}" if r.get("where") else ""))
    if s.get("indexes"):
        tolerated("baseline_scans", SERVER_LABELS["scans"], s["scans"], s["baseline_scans"],
                  lambda x: f"`{x['table']}`: {x['plan']} · `{x['sql'][:120]}`"
                  + (f" {x['where']}" if x.get("where") else "")
                  + (" · " + T("overdue since {date}").format(date=x["until"]) if x.get("overdue") else ""))
    if s.get("unexplained"):
        details.extend([f"<details><summary>{T('Fixed SQL the index check could not read')}: "
                        f"{len(s['unexplained'])}</summary>", ""])
        details.extend(f"- 🟡 `{w}`" for w in s["unexplained"][:40])
        details.extend(["", "</details>", ""])
    if "unpaged" in s and s["routes"]:
        tolerated("baseline_unpaged", SERVER_LABELS["unpaged"], s["unpaged"], s["baseline_unpaged"],
                  lambda r: f"`{r['route']}`: {r.get('problem', '')}")
    if s.get("fetch") or s.get("baseline_fetch"):
        tolerated("baseline_fetch", SERVER_LABELS["fetch"], s["fetch"], s["baseline_fetch"],
                  lambda c: f"`{c['file']}:{c['line']}` {c['rule']} · `{c['text'][:100]}`")
    # A part main measured that this PR no longer runs (source or migrations
    # removed from the config) would just drop out of the panel: red instead.
    if bs and not s.get("errors"):
        mine = s.get("measured") or {}
        for kind in ("scans", "unpaged", "fetch"):
            if measured_on_main("baseline_" + kind) and not mine.get(kind, True):
                row(False, False, T(SERVER_LABELS[kind]), T("not measured in this PR"), T("main measured it"), "—")
                hard.append(SERVER_LABELS[kind])
    return hard


AUTH_LABELS = {"A0": "Login: declaration (.quality/auth.json)", "A1": "Login A1: method and password",
               "A2": "Login A2: cheap filter before the costly step", "A3": "Login A3: Turnstile on the server",
               "A4": "Login A4: same answer for known and unknown", "A5": "Login A5: never lock the owner out",
               "A6": "Login A6: attempt event without personal data",
               "A8": "Login A8: sign in with Google"}


def auth_rows(x, bx, row, details):
    """Panel rows of the login check. Every failure is hard (a rule: fails on
    the first run and with --no-fail). In mode "baseline" the findings listed in
    the repository's baseline are tolerated, and that list may not grow."""
    hard = []
    excepted = set(x.get("exception_ids") or [])
    weaker = []
    if bx:
        # What main checked and this change stops checking.
        weaker += [f"route_removed:{r}" for r in bx.get("routes") or [] if r not in (x.get("routes") or [])]
        before_src, src = set(bx.get("source") or ["."]), set(x.get("source") or ["."])
        def covered(old_dir):  # still read: the folder itself or one above it
            o = os.path.normpath(old_dir)
            return any(n == "." or o == n or o.startswith(n + "/") for n in map(os.path.normpath, src))
        if bx.get("routes") and not all(covered(o) for o in before_src):
            weaker.append("source_narrowed")
        weaker += [f"d1_calls_removed:{c}" for c in bx.get("d1_calls") or [] if c not in (x.get("d1_calls") or [])]
        if (bx.get("routes") or bx.get("delegated_to")) and bx.get("mode") == "absolute" and x.get("mode") == "baseline":
            weaker.append("mode:baseline")
        own = x.get("routes") and "login:false" not in (x.get("escapes") or [])
        if bx.get("delegated_to") and not x.get("delegated_to") and not own:
            # Dropping the declaration would let a login of its own in unseen;
            # declaring the routes of one is the only silent way out.
            weaker.append("delegation_removed")
            excepted -= {w for w in ("delegation_removed",) if w in (bx.get("exception_ids") or [])}
        if bx.get("delegated_to"):
            # A new step-up file or another login repository needs an entry
            # that main did not have: an old one never covers it.
            new = [f"step_up_added:{f}" for f in x.get("step_up") or [] if f not in (bx.get("step_up") or [])]
            if x.get("delegated_to") and x["delegated_to"] != bx["delegated_to"]:
                new.append(f"delegated_to:{x['delegated_to']}")
            weaker += new
            excepted -= {w for w in new if w in (bx.get("exception_ids") or [])}
        # The switch to baseline fails even with the exception every baseline
        # repository carries: a repository never goes back from absolute.
        weaker = [w for w in weaker if w == "mode:baseline" or w not in excepted]
    if weaker:
        row(False, True, T("Login: check weaker than main"), str(len(weaker)), T("none without an exception"), "—")
        hard.append("login check weaker than main")
        details += [f"<details open><summary>{T('Login: check weaker than main')}</summary>", ""]
        details += [f"- 🔴 `{w}`" for w in weaker] + ["", "</details>", ""]
    if x.get("delegated_to") and not x["errors"] and not any(f["id"].startswith("A0:own-login") for f in x["findings"]):
        row(True, True, T("Login: delegated"), T("to {repo}").format(repo=x["delegated_to"]), T("no login of its own"), "—")
    if x.get("exceptions"):
        row(True, True, T("Login: active exceptions"), str(len(x["exceptions"])), T("listed below"), "—")
        details += [f"<details><summary>{T('Login: active exceptions')}</summary>", ""]
        if x.get("delegated_to"):
            files = ", ".join(f"`{f}`" for f in x.get("step_up") or []) or "—"
            details += ["- 🟡 " + T("login delegated to `{repo}`; step-up files: {files}").format(
                repo=x["delegated_to"], files=files)]
        details += [f"- 🟡 `{e['hatch']}`: {e['reason']} ({e['approved_by']}, {e['date']})" for e in x["exceptions"]]
        details += ["", "</details>", ""]
    for note in x.get("notes") or []:
        details += [f"> {note}", ""]
    if x["errors"]:
        row(False, True, T("Login: configuration"), str(len(x["errors"])), T("none"), "—")
        hard.append("login configuration")
        details += [f"<details open><summary>{T('Login: configuration')}</summary>", ""]
        details += [f"- {e}" for e in x["errors"]] + ["", "</details>", ""]
    before = set((bx or {}).get("baseline") or [])
    grew = [i for i in x["tolerated"] if i["id"] not in before] if bx and bx.get("login") else []
    for rule in sorted({f["rule"] for f in x["findings"] + x["tolerated"]} | ({"A3", "A4", "A5"} if x["checks"] else set())):
        bad = [f for f in x["findings"] if f["rule"] == rule]
        tol = [f for f in x["tolerated"] if f["rule"] == rule]
        gr = [f for f in grew if f["rule"] == rule]
        ok = not bad and not gr
        now = str(len(bad)) + (" (" + T("{n} in the baseline").format(n=len(tol)) + ")" if tol else "")
        row(ok, bool(tol), T(AUTH_LABELS.get(rule, rule)), now, T("none; baseline never grows"), "—")
        if not ok:
            hard.append(AUTH_LABELS.get(rule, rule))
        if bad or tol:
            details += [f"<details{' open' if bad else ''}><summary>{T(AUTH_LABELS.get(rule, rule))}</summary>", ""]
            details += [f"- 🔴 `{f['where']}`: {f['msg']}" for f in bad]
            details += [f"- 🔴 {T('new in the baseline')}: `{f['id']}`" for f in gr]
            details += [f"- 🟡 `{f['where']}`: {f['msg']} ({T('baseline')})" for f in tol if f not in gr]
            details += ["", "</details>", ""]
    if not hard and x["login"] and not x.get("delegated_to"):
        row(True, False, T("Login (policy A0-A8)" if x.get("google") else "Login (policy A0-A7)"), T("all checked"), T("none failing"), "—")
    return hard


def obs_rows(o, bo, row, details):
    """Panel rows of the logs and request id checks. Returns the failures (all hard)."""
    hard = []
    bo = bo or {}
    if not bo.get("console_ran"):
        bo = {}  # the lint did not run on main (bad config, old kit): nothing to compare with
    if o["errors"]:
        row(False, True, T(OBS_LABELS["config"]), str(len(o["errors"])), T("none"), "—")
        hard.append("logs check configuration")
        details += [f"<details open><summary>{T(OBS_LABELS['config'])}</summary>", ""]
        details += [f"- {e}" for e in o["errors"]] + ["", "</details>", ""]
    if o["routes"] or o["log_problems"]:
        bad = [r for r in o["routes"] if not r["ok"]]
        ok = not bad and not o["log_problems"]
        now = f"{len(o['routes']) - len(bad)}/{len(o['routes'])} " + T("routes")
        if o["log_problems"]:
            now += "; " + T("{n} log problems").format(n=len(o["log_problems"]))
        row(ok, False, T(OBS_LABELS["ids"]), now, T("every route and every line"), "—")
        if not ok:
            hard.append("request id and logs")
            details += [f"<details open><summary>{T(OBS_LABELS['ids'])}</summary>", ""]
            details += [f"- 🔴 `{r['route']}`: " + "; ".join(r["problems"]) for r in bad]
            details += [f"- 🔴 {p['problem']} ({p['count']}): `{p['example']}`" for p in o["log_problems"]]
            details += ["", "</details>", ""]
    cases = o["console"]
    allowed = o.get("console_allowed", 0)
    over = max(0, len(cases) - allowed)
    grew = bool(bo) and o.get("baseline_console", 0) > bo.get("baseline_console", 0)
    if cases or allowed:
        ok = not over and not grew
        now = str(len(cases)) + (" (" + T("{n} in the baseline").format(n=min(len(cases), allowed)) + ")" if allowed else "")
        vs = "—" if not bo else arrow(len(cases) - len(bo.get("console", [])), higher_is_better=False)
        row(ok, bool(cases), T(OBS_LABELS["console"]), now, T("none; baseline never grows"), vs)
        if not ok:
            hard.append(OBS_LABELS["console"])
        if cases:
            details += [f"<details{' open' if not ok else ''}><summary>{T(OBS_LABELS['console'])}</summary>", ""]
            details += [f"- {'🔴' if not ok else '🟡'} `{c['file']}:{c['line']}` `{c['text']}`" for c in cases[:40]]
            details += ["", "</details>", ""]
    elif not o["errors"]:
        row(True, False, T(OBS_LABELS["console"]), "0", T("none; baseline never grows"),
            "—" if not bo else arrow(-len(bo.get("console", [])), higher_is_better=False))
    return hard


DUP_LABEL = "Code duplication (jscpd)"
DUP_HELPERS = "Helper names declared in 3+ files (warning only)"


def new_clones(base, head):
    """Clones of head that main did not have. A clone is old when main had the
    same block (even moved or renamed) or a clone between the same two files;
    each old clone is used once, so a second copy of a block is new."""
    by_hash = Counter(c["hash"] for c in base)
    by_pair = Counter((c["a"], c["b"]) for c in base)
    old = [False] * len(head)
    # First the clones main had by content, so that a new clone between the
    # same two files cannot use up the credit of an old one.
    for n, c in enumerate(head):
        if by_hash[c["hash"]] > 0:
            by_hash[c["hash"]] -= 1
            pair = (c["a"], c["b"])
            if by_pair[pair] > 0:
                by_pair[pair] -= 1
            old[n] = True
    # Then, of what is left, those between a pair of files main had a clone for.
    for n, c in enumerate(head):
        pair = (c["a"], c["b"])
        if not old[n] and by_pair[pair] > 0:
            by_pair[pair] -= 1
            old[n] = True
    return [c for n, c in enumerate(head) if not old[n]]


def dup_rows(d, bd, row, details):
    """Panel rows of the duplication check. Returns (hard, soft): hard = the
    check could not run in gate mode; soft = gate mode and the code got more
    duplicated than main (--no-fail turns it off like the other comparisons).
    Warn mode never fails."""
    hard, soft = [], []
    gate = d.get("mode") == "gate"
    if d.get("errors"):
        row(False if gate else True, True, T("Duplication: configuration"), str(len(d["errors"])), T("none"), "—")
        details += [f"<details open><summary>{T('Duplication: configuration')}</summary>", ""]
        details += [f"- {e}" for e in d["errors"]] + ["", "</details>", ""]
        if gate:
            hard.append("duplication configuration")
        return hard, soft
    pct = d["percentage"]
    tol = d.get("tolerance", 0.5)
    if bd is None:
        details += [T("No duplication numbers from main: this is the baseline."), ""]
    comparable = bd is not None and not bd.get("errors")
    # A main whose list was cut short cannot tell old clones from new ones: only the share is judged then.
    cut = comparable and bd.get("clones", 0) > len(bd.get("clone_list") or [])
    new = new_clones(bd.get("clone_list") or [], d.get("clone_list") or []) if comparable and not cut else []
    grew = comparable and pct > bd["percentage"] + tol
    regressed = bool(new) or grew
    ok = not (gate and regressed)
    vs = "—" if not comparable else arrow(pct - bd["percentage"], 1, higher_is_better=False)
    now = f"{bar(min(pct / 10, 1))} {num(pct, 1)}% · " + T("{n} clones").format(n=d["clones"])
    if new:
        now += " (" + T("{n} new").format(n=len(new)) + ")"
    if gate:
        limit = T("main + {t} points, no new clone").format(t=num(tol, 1))
    else:
        limit = T("warning only")
    row(ok, bool(d["clones"]) or (regressed and not gate), T(DUP_LABEL), now, limit, vs)
    if gate and regressed:
        soft.append(DUP_LABEL)
    show = new if new else d["clone_list"][:15]
    if show:
        mark = ("🔴" if gate else "🟡") if new else "🟡"
        title = T(DUP_LABEL) + ": " + (T("new") if new else T("existing")) + f" ({len(show)})"
        details += [f"<details{' open' if new and gate else ''}><summary>{title}</summary>", ""]
        details += [f"- {mark} `{c['a']}:{c['a_line']}` = `{c['b']}:{c['b_line']}` ({T('{n} lines').format(n=c['lines'])})"
                    for c in show]
        details += ["", "</details>", ""]
    if grew and not new:
        details += [f"- {T('The share of duplicated lines grew beyond the tolerance')}: "
                    f"{num(bd['percentage'], 1)}% → {num(pct, 1)}%", ""]

    helpers = d.get("helpers") or []
    old = {(h.get("lang"), h["name"]): set(h["files"]) for h in (bd or {}).get("helpers", [])} if comparable else None
    flagged = []
    for h in helpers:
        added = sorted(set(h["files"]) - (old.get((h.get("lang"), h["name"]), set()) if old is not None else set()))
        flagged.append((h, added if old is not None else []))
    n_new = sum(1 for _, added in flagged if added)
    hvs = "—" if not comparable else arrow(len(helpers) - len(bd.get("helpers") or []), higher_is_better=False)
    row(True, bool(helpers), T(DUP_HELPERS),
        str(len(helpers)) + (" (" + T("{n} new").format(n=n_new) + ")" if n_new else ""), T("warning only"), hvs)
    if helpers:
        details += [f"<details{' open' if n_new else ''}><summary>{T(DUP_HELPERS)} ({len(helpers)})</summary>", ""]
        for h, added in sorted(flagged, key=lambda x: (not x[1], x[0]["name"]))[:40]:
            files = ", ".join(f"`{x}`" + (" (" + T("new") + ")" if x in added else "") for x in h["files"][:8])
            more = f" … {T('{n} more').format(n=len(h['files']) - 8)}" if len(h["files"]) > 8 else ""
            details.append(f"- 🟡 `{h['name']}` ({len(h['files'])}): {files}{more}")
        details += ["", "</details>", ""]
    return hard, soft


def compare(a):
    global LANG, PT
    LANG = a.lang
    if LANG == "pt":
        PT = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel_pt.json")))
    head = json.load(open(a.head))["metrics"]
    base_doc = None if a.base == "-" else json.load(open(a.base))
    base = None if base_doc is None else base_doc["metrics"]
    base_scope = (base_doc or {}).get("lint_scope")
    first = base is None
    base = base or {}
    rows, details, failed, hard_failed = [], [], [], []

    def row(ok, warn, item, now, limit, vs):
        rows.append(f"| {dot(ok, warn)} | {item} | {now} | {limit} | {vs} |")

    if "tests" in head:
        t, bt = head["tests"], base.get("tests")
        good = t["failed"] == 0 and t["exit"] == 0
        ok = first or (good and (not bt or t["passed"] >= bt["passed"]))
        vs = "—" if not bt else arrow(t["passed"] - bt["passed"])
        row(ok, not good, T("Tests"), T("{p} pass, {f} fail").format(p=t["passed"], f=t["failed"]),
            T("none fails; never fewer"), vs)
        if not ok:
            failed.append("tests")

    for name, label in CASE_METRICS:
        if name not in head:
            continue
        cases = head[name]
        known = name in base
        new = [] if first or not known else new_cases(base[name], cases)
        if name == "eslint":
            # Cases of a rule main did not run are baseline: they warn, never fail.
            new = [c for c in new if not unmeasured(c, base_scope)]
        old = len(cases) - len(new)
        gate = name not in WARN_ONLY and not (name in SMELLS and head.get("smells_meta", {}).get("mode") != "gate")
        ok = not (new and gate)
        vs = "—" if first or not known else arrow(len(cases) - len(base[name]), higher_is_better=False)
        extra = " (" + T("{n} new").format(n=len(new)) + ")" if new else ""
        row(ok, len(cases) > 0, T(label), f"{len(cases)}{extra}", T("none new") if gate else T("warning only"), vs)
        if not ok:
            failed.append(label)
        show = new if new else cases
        if show:
            title = f"{T(label)}: {T('new') if new else T('existing')} ({len(show)})"
            details += [f"<details><summary>{title}</summary>", "", T("| Where | Rule | Detail |"), "|---|---|---|"]
            for c in show[:60]:
                where = f"{c['file']}:{c['line']}" if c.get("line") else c["file"]
                text = c.get("masked") if name == "data" else c["text"]
                if c.get("detail"):
                    text = f"{text} ({c['detail']})" if text else c["detail"]
                text = (text or "").replace("|", "\\|")[:90]
                details.append(f"| `{where}` | {c['rule']} | {text} |")
            if len(show) > 60:
                details.append("| … | | " + T("{n} more").format(n=len(show) - 60) + " |")
            details += ["", "</details>", ""]

    if "bundle" in head:
        b, bb = head["bundle"], base.get("bundle")
        growth = (b["gzip_kb"] - bb["gzip_kb"]) / bb["gzip_kb"] * 100 if bb and bb["gzip_kb"] else 0
        parts = b.get("parts")
        # With budgets per part the total is measured and shown but does not block.
        ok = first or bool(parts) or growth <= a.bundle_growth_pct
        over = bool(b.get("max_kb")) and not parts and b["gzip_kb"] > b["max_kb"]
        frac = b["gzip_kb"] / b["max_kb"] if b.get("max_kb") and not parts else 0
        grow = T("grow up to {g}%").format(g=num(a.bundle_growth_pct))
        lim = T("max {m} kB").format(m=num(b["max_kb"])) + "; " + grow if b.get("max_kb") else grow
        if parts:
            lim = T("informational (budgets per part)")
        vs = "—" if not bb else arrow(b["gzip_kb"] - bb["gzip_kb"], 1, higher_is_better=False)
        row(ok, over, T("Bundle size (JS+CSS, gzip)"),
            f"{bar(frac) + ' ' if frac else ''}{num(b['gzip_kb'], 1)} kB", lim, vs)
        if not ok:
            failed.append("bundle size")
        old_parts = {x["name"]: x for x in (bb or {}).get("parts", [])}
        for part in parts or []:
            prev = old_parts.get(part["name"])
            pg = (part["gzip_kb"] - prev["gzip_kb"]) / prev["gzip_kb"] * 100 if prev and prev["gzip_kb"] else 0
            p_over = bool(part["max_kb"]) and part["gzip_kb"] > part["max_kb"]
            p_ok = first or (not p_over and pg <= a.bundle_growth_pct)
            pfrac = part["gzip_kb"] / part["max_kb"] if part["max_kb"] else 0
            plim = (T("max {m} kB").format(m=num(part["max_kb"])) + "; " if part["max_kb"] else "") + grow
            pvs = "—" if not prev else arrow(part["gzip_kb"] - prev["gzip_kb"], 1, higher_is_better=False)
            label = T("initial load") if part["name"] == "initial" else "`" + part["name"] + "`"
            row(p_ok, False, T("Bundle part") + " " + label,
                f"{bar(pfrac) + ' ' if pfrac else ''}{num(part['gzip_kb'], 1)} kB", plim, pvs)
            if not p_ok:
                failed.append("bundle part " + part["name"])

    if "lighthouse" in head:
        bl = base.get("lighthouse", {})
        for cat, label in LH_CATEGORIES:
            scores = {p: s[cat] for p, s in head["lighthouse"].items() if cat in s}
            if not scores:
                continue
            worst_page = min(scores, key=scores.get)
            worst = scores[worst_page]
            prev = [bl[p][cat] for p in scores if cat in bl.get(p, {})]
            drop = any(bl[p][cat] - scores[p] > 5 for p in scores if cat in bl.get(p, {}))
            vs = "—" if not prev else arrow(worst - min(prev))
            row(True, worst < 90 or drop, "Lighthouse " + T(label) + " " + T("(worst page)"),
                f"{bar(worst / 100)} {worst} `{worst_page}`", T("min 90 (warning only)"), vs)

    if "site_rules" in head:
        sr = head["site_rules"]
        if sr.get("errors"):
            row(False, True, T("Site rules: configuration"), str(len(sr["errors"])), T("none"), "—")
            hard_failed.append("site rules configuration")
            failed.append("site rules configuration")
            details += [f"<details open><summary>{T('Site rules: configuration')}</summary>", ""]
            details += [f"- {e}" for e in sr["errors"]] + ["", "</details>", ""]
        if sr.get("mode") == "absolute":
            for k in SITE_RULES:
                if head.get(k):
                    label = dict(CASE_METRICS)[k]
                    hard_failed.append(label)
                    if label not in failed:
                        failed.append(label)
                    # Absolute: any case fails, so the row is red and the limit is "none".
                    rows[:] = [r.replace("| 🟡 |", "| 🔴 |", 1).replace(f"| {T('none new')} |", f"| {T('none')} |")
                               if f"| {T(label)} |" in r else r for r in rows]
        for note in sr.get("notes") or []:
            if isinstance(note, dict):
                note = T(SITE_NOTE).format(**note)
            details += [f"🟡 {T('Site rules: note')}: {note}", ""]
        if sr.get("excepted"):
            details += [T("Site rules: {n} cases covered by registered exceptions (web-budget.json).").format(
                n=sr["excepted"]), ""]

    if "knip_meta" in head:
        km = head["knip_meta"]
        if km.get("errors"):
            row(False, True, T("Unused code: configuration"), str(len(km["errors"])), T("none"), "—")
            hard_failed.append("knip configuration")
            failed.append("knip configuration")
            details += [f"- {e}" for e in km["errors"]] + [""]
        if km.get("mode") == "absolute" and head.get("knip"):
            label = dict(CASE_METRICS)["knip"]
            hard_failed.append(label)
            if label not in failed:
                failed.append(label)
            rows[:] = [r.replace("| 🟡 |", "| 🔴 |", 1).replace(f"| {T('none new')} |", f"| {T('none')} |")
                       if f"| {T(label)} |" in r else r for r in rows]

    dup_hard = []
    if "duplication" in head:
        hard, soft = dup_rows(head["duplication"], base.get("duplication"), row, details)
        dup_hard = hard
        failed += hard + soft
        hard_failed += hard
    elif (base.get("duplication") or {}).get("mode") == "gate":
        # A gate main ran that this PR dropped (input removed) must not pass in silence.
        row(False, False, T(DUP_LABEL), T("not measured in this PR"), T("main measured it"), "—")
        failed.append(DUP_LABEL)
        hard_failed.append(DUP_LABEL)
        dup_hard = [DUP_LABEL]

    if "budget" in head:
        hard, soft = budget_rows(head["budget"], base.get("budget"), first, row, details)
        failed += hard + soft
        hard_failed += hard

    login_hard = []
    if "auth" in head and (head["auth"]["login"] or head["auth"].get("exceptions")
                           or (base.get("auth") or {}).get("routes")
                           or (base.get("auth") or {}).get("delegated_to")):
        hard = login_hard = auth_rows(head["auth"], base.get("auth"), row, details)
        failed += hard
        hard_failed += hard

    db_hard = []
    rule_hard = []  # other always-on rules (slo.json, logs)
    if "server_queries" in head:
        hard = db_hard = server_rows(head["server_queries"], base.get("server_queries"), row, details)
        failed += hard
        hard_failed += hard

    if "slo" in head:
        v = head["slo"]
        if v["errors"]:
            row(False, False, T("Service level objective (slo.json)"), str(len(v["errors"])), T("a valid target"), "—")
            failed.append("slo.json")
            hard_failed.append("slo.json")
            rule_hard.append("slo.json")
            details += [f"<details open><summary>{T('Service level objective (slo.json)')}</summary>", ""]
            details += [f"- {e}" for e in v["errors"]] + ["", "</details>", ""]
        else:
            row(True, False, T("Service level objective (slo.json)"),
                f"{v['availability_pct']}% · p95 {v['latency_p95_ms']} ms · {v['owner']}", T("a valid target"), "—")

    if "observability" in head:
        hard = obs_rows(head["observability"], base.get("observability"), row, details)
        failed += hard
        hard_failed += hard
        rule_hard += hard

    # A check main ran that this PR dropped (input removed) would just leave
    # the panel: red instead, as for the database checks.
    for key, label in (("slo", "Service level objective (slo.json)"),
                       ("observability", "Request id and JSON log per request")):
        if key in base and key not in head:
            row(False, False, T(label), T("not measured in this PR"), T("main measured it"), "—")
            failed.append(label)
            hard_failed.append(label)
            rule_hard.append(label)

    if "audit" in head:
        v, bv = head["audit"], base.get("audit")
        serious = v["critical"] + v["high"]
        ok = first or not bv or serious <= bv["critical"] + bv["high"]
        vs = "—" if not bv else arrow(serious - bv["critical"] - bv["high"], higher_is_better=False)
        row(ok, sum(v.values()) > 0, T("Vulnerable dependencies (npm audit)"),
            T("{c} critical, {h} high, {m} moderate, {l} low").format(
                c=v["critical"], h=v["high"], m=v["moderate"], l=v["low"]),
            T("high+critical never more"), vs)
        if not ok:
            failed.append("vulnerable dependencies")
        pk = head.get("audit_packages") or {}
        if pk:
            details += [f"<details><summary>{T('Vulnerable packages')}</summary>", "", T("| Package | Severity |"), "|---|---|"]
            details += [f"| `{n}` | {s} |" for n, s in sorted(pk.items(), key=lambda x: SEVERITIES.index(x[1]) if x[1] in SEVERITIES else 9)]
            details += ["", "</details>", ""]

    title = T("## Web health (baseline)") if first else T("## Web health (against main)")
    out = [title, "", T("| | Item | Now | Limit | vs main |"), "|---|---|---|---|---|", *rows, ""]
    if first and hard_failed:
        out += [T("First measure: only the rules in 🔴 fail; the rest is \"never worse\" from now on."), ""]
    elif first:
        out += [T("First measure: nothing fails; from now on, \"never worse\"."), ""]
    out += details
    print("\n".join(out))
    if hard_failed and a.no_fail:
        site = {dict(CASE_METRICS)[k] for k in SITE_RULES} | {"site rules configuration"}
        unused = {dict(CASE_METRICS)["knip"], "knip configuration"}
        rules = set(db_hard) | set(rule_hard) | set(login_hard)
        dups = set(dup_hard)
        groups = [("Performance budget", [x for x in hard_failed if x not in site | unused | rules | dups]),
                  ("Duplication", [x for x in hard_failed if x in dups]),
                  ("Rule broken", [x for x in hard_failed if x in rules]),
                  ("Site rules", [x for x in hard_failed if x in site]),
                  ("Unused code", [x for x in hard_failed if x in unused])]
        for name, broken in groups:
            if broken:
                print(f"::error::{name}: {', '.join(broken)}", file=sys.stderr)
        return 1
    if failed and not a.no_fail:
        print(f"::error::Health got worse than main: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--root", default=".")
    c.add_argument("--eslint")
    c.add_argument("--typed-files")  # JSON list written by the kit lint config
    c.add_argument("--tsc", action="append", help="tsc output; 'dir:file' prefixes paths with dir")
    c.add_argument("--html")
    c.add_argument("--links")
    c.add_argument("--bundle")
    c.add_argument("--bundle-max-kb", type=float, default=0)
    c.add_argument("--bundle-parts", help="JSON with budgets per part (initial load, named chunks)")
    c.add_argument("--lhci")
    c.add_argument("--lh-categories", default="performance accessibility best-practices seo")
    c.add_argument("--audit", action="append", help="npm audit --json; 'dir:file' labels packages")
    c.add_argument("--tests")
    c.add_argument("--tests-exit", type=int, default=0)
    c.add_argument("--pass-regex", default=r"^\s*(ok|✓|✔|PASS)\b")
    c.add_argument("--fail-regex", default=r"^\s*(FALHOU|not ok|✗|✘|FAIL)\b")
    c.add_argument("--data")
    c.add_argument("--modern", help="ESLint JSON of the Baseline CSS check")
    c.add_argument("--budget", help="budget.py check output")
    c.add_argument("--server-queries", help="server_queries.py check output")
    c.add_argument("--query-loop", help="tools/query_in_loop.mjs output (cases)")
    c.add_argument("--timeouts", help="timeout_check.py output (cases)")
    c.add_argument("--smells", help="tools/smells.mjs output (cases)")
    c.add_argument("--smells-mode", choices=["warn", "gate"], default="warn")
    c.add_argument("--knip", help="knip --reporter json output")
    c.add_argument("--knip-mode", choices=["absolute", "baseline"], default="baseline")
    c.add_argument("--duplication", help="duplication.py check output")
    c.add_argument("--site-rules", help="site_rules.py check output")
    c.add_argument("--auth", help="auth_check.py check output")
    c.add_argument("--observability", help="server_observability.py check output")
    c.add_argument("--slo", help="slo.py validate output")
    c.add_argument("--legacy", action="append", help="'dir:file' from modern-web-guidance legacy-scan --json")
    k = sub.add_parser("compare")
    k.add_argument("base")
    k.add_argument("head")
    k.add_argument("--bundle-growth-pct", type=float, default=10.0)
    k.add_argument("--no-fail", action="store_true")
    k.add_argument("--lang", choices=["en", "pt"], default="en", help="panel language")
    a = p.parse_args()
    return collect(a) if a.cmd == "collect" else compare(a)


if __name__ == "__main__":
    sys.exit(main())
