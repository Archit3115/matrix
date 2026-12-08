"""End-to-end smoke test: install Matrix into a throwaway folder and query it.

    python tests/smoke.py [--keep]

Stdlib only, any Python 3.10+, any OS. Everything happens under one temp
folder: a small sample corpus (Python, SQL, Markdown with cross references),
a sandboxed MATRIX_HOME and a sandboxed HOME / USERPROFILE, so the real
user's registry, launcher folder and Claude Code settings are never touched.

Checks: setup.py installs and builds; graph.json has nodes and edges;
graph.html exists and loads nothing from the network; query.py find / stats
work; scopes.py list shows the new universe; the Python source imports only
the standard library. Exits non-zero on the first failure.

tests/selftest.py reuses make_corpus() and install() from this file.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from html.parser import HTMLParser

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "matrix")

# The page self-test searches for "Sales" and needs at least two hits, so the
# corpus keeps several sales-named nodes. Its camera tests are sensitive to the
# graph's shape: this corpus is known to pass all of them in webgl and nogl.
CORPUS = {
    "README.md": """
        # Sample shop

        A tiny sample project: models, reports and a SQL schema. See [[architecture]].
        """,
    "app/models.py": '''
        """Order and customer models."""


        class Customer:
            def __init__(self, name):
                self.name = name


        class Order:
            def __init__(self, customer, total):
                self.customer = customer
                self.total = total

            def apply_discount(self, pct):
                return round_total(self.total * (1 - pct))


        def round_total(value):
            return round(value, 2)
        ''',
    "app/reports.py": '''
        """Sales reporting."""
        from app.models import Order, round_total

        SALES_SQL = """
        SELECT o.order_id, o.total
        FROM sales.Orders o
        JOIN sales.Customers c ON c.customer_id = o.customer_id
        """


        def monthly_sales(rows):
            return round_total(sum(r.total for r in rows))


        def load_sales_orders(conn):
            return [Order(None, r[1]) for r in conn.execute(SALES_SQL)]
        ''',
    "app/service.py": """
        from app.reports import monthly_sales, load_sales_orders


        class UserService:
            def sales_summary(self, conn):
                return monthly_sales(load_sales_orders(conn))
        """,
    "docs/architecture.md": """
        # Architecture

        The [[UserService]] reads orders through `load_sales_orders` and rolls them up
        with `monthly_sales`. See [the schema](../sql/schema.sql).

        ## Sales reporting

        Monthly sales come from the MonthlySales view over sales.Orders.

        ### [MEASURED] APP-API-014 - sales.Orders retains inactive rows

        Cancelled orders stay in [[Orders]] with a zero total.
        """,
    "app/.env": "SMOKE_SECRET_VALUE=do-not-index\n",
    "app/.env.example": "API_KEY=\n",
    "docs/flow.mmd": "flowchart LR\n  a --> b\n",
    "sql/schema.sql": """
        CREATE TABLE sales.Customers (customer_id INT PRIMARY KEY, name NVARCHAR(100));
        CREATE TABLE sales.Orders (order_id INT PRIMARY KEY, customer_id INT, total DECIMAL(10,2));
        CREATE VIEW sales.MonthlySales AS
        SELECT customer_id, SUM(total) AS total FROM sales.Orders GROUP BY customer_id;
        """,
}


class Fail(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise Fail(msg)


def make_corpus(folder):
    """Write the sample corpus into folder (created if missing)."""
    for rel, text in CORPUS.items():
        path = os.path.join(folder, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(textwrap.dedent(text).lstrip("\n"))


def sandbox_env(base):
    """Environment that keeps every per-user path inside base."""
    user = os.path.join(base, "user")
    home = os.path.join(base, "matrix_home")
    for d in (user, home):
        os.makedirs(d, exist_ok=True)
    env = dict(os.environ, MATRIX_HOME=home, HOME=user, USERPROFILE=user,
               PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    for k in ("LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        if k in env:
            env[k] = user
    return env


def run(args, env, timeout=600):
    """Run a script with this interpreter (never -I: the scripts import their siblings)."""
    p = subprocess.run([sys.executable, *args], env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if p.returncode != 0:
        raise Fail(f"{os.path.basename(args[0])} {' '.join(args[1:])} exited {p.returncode}\n"
                   f"--- stdout\n{p.stdout}\n--- stderr\n{p.stderr}")
    return p.stdout


def install(base):
    """Corpus + sandboxed install under base. Returns (target, install dir, env)."""
    target = os.path.join(base, "sample")
    make_corpus(target)
    env = sandbox_env(base)
    out = run([os.path.join(SRC, "setup.py"), target, "--no-launcher",
               "--python", sys.executable], env)
    mx = os.path.join(target, ".claude", "matrix")
    check(os.path.isfile(os.path.join(mx, "query.py")), f"setup.py did not install into {mx}\n{out}")
    return target, mx, env


class Offline(HTMLParser):
    """Collects every attribute or inline style that would load from the network."""

    REMOTE = re.compile(r"\s*(https?:)?//", re.I)
    URL = re.compile(r"url\(\s*['\"]?(https?:)?//", re.I)

    def __init__(self):
        super().__init__()
        self.bad, self.in_style = [], False

    def handle_starttag(self, tag, attrs):
        self.in_style = tag == "style"
        for k, v in attrs:
            if not v:
                continue
            if k in ("src", "href", "srcset", "data") and self.REMOTE.match(v):
                if not (tag == "a" and k == "href"):     # plain links are fine
                    self.bad.append(f"<{tag} {k}={v[:80]}>")
            elif k == "style" and self.URL.search(v):
                self.bad.append(f"<{tag} style=url(...)>")

    def handle_endtag(self, tag):
        self.in_style = False

    def handle_data(self, data):
        if self.in_style and self.URL.search(data):
            self.bad.append("<style> url(remote)")


def stdlib_only():
    """Imports in matrix/*.py and tests/*.py that are neither stdlib nor local."""
    local = set()
    files = []
    for folder in (SRC, os.path.join(REPO, "tests")):
        for name in sorted(os.listdir(folder)):
            if name.endswith(".py"):
                local.add(name[:-3])
                files.append(os.path.join(folder, name))
    allowed = set(sys.stdlib_module_names) | local | {"__future__"}
    bad = []
    for path in files:
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                mods = [node.module]
            else:
                continue
            for m in mods:
                if m.split(".")[0] not in allowed:
                    bad.append(f"{os.path.relpath(path, REPO)}:{node.lineno}: {m}")
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")

    base = tempfile.mkdtemp(prefix="matrix-smoke-")
    steps = 0

    def ok(msg):
        nonlocal steps
        steps += 1
        print(f"ok   {msg}", flush=True)

    try:
        bad = stdlib_only()
        check(not bad, "non-stdlib imports:\n  " + "\n  ".join(bad))
        ok("python source imports the standard library only")

        target, mx, env = install(base)
        ok(f"setup.py installed into {os.path.relpath(mx, base)}")

        with open(os.path.join(mx, "config.json"), encoding="utf-8") as fh:
            out_dir = os.path.normpath(os.path.join(mx, json.load(fh).get("out_dir") or "out"))
        with open(os.path.join(out_dir, "graph.json"), encoding="utf-8") as fh:
            graph = json.load(fh)
        nodes, edges = graph.get("nodes") or [], graph.get("edges") or graph.get("links") or []
        check(len(nodes) > 0 and len(edges) > 0, f"graph.json: {len(nodes)} nodes, {len(edges)} edges")
        ok(f"graph.json has {len(nodes)} nodes and {len(edges)} edges")

        # Matrix never indexes itself: not the install dir, not its output, whatever
        # spelling the root uses (macOS temp folders sit behind /var -> /private/var).
        own = sorted({n["file"] for n in nodes if "/.claude/matrix/" in "/" + (n.get("file") or "")})
        check(not own, f"graph.json indexes Matrix's own install dir: {own[:5]}")
        ok("the install dir and its output are not indexed")

        # galaxies: the most connected node is the core; a tie for it splits the type
        sys.path.insert(0, SRC)
        import viz as vizmod
        fn = lambda i: {"id": f"f{i}", "type": "function", "file": "a.py"}
        tie = {"nodes": [fn(i) for i in range(8)] + [{"id": "doc", "type": "doc", "file": "r.md"}],
               "edges": [{"src": f"f{a}", "dst": f"f{b}"} for a, b in
                         ((0, 2), (0, 3), (0, 4), (1, 5), (1, 6), (1, 7))]
                        + [{"src": "f0", "dst": "doc"}, {"src": "f1", "dst": "doc"}]}
        uni = vizmod.build_universe(tie)
        part, sun = uni.get("part"), uni["sun"]
        check(part and part[0] != part[1] and all(part[k] == part[0] for k in (2, 3, 4))
              and all(part[k] == part[1] for k in (5, 6, 7)) and {0, 1} <= set(sun),
              f"a tie for the most connections did not split the galaxy around both hubs: {uni}")
        lone = {"nodes": [fn(0), fn(1), fn(2)] + [{"id": f"d{i}", "type": "doc", "file": "r.md"} for i in range(3)],
                "edges": [{"src": "f0", "dst": f"d{i}"} for i in range(3)] + [{"src": "f1", "dst": "d0"}]}
        uni = vizmod.build_universe(lone)
        check(0 in uni["sun"] and "part" not in uni, f"a galaxy's core was demoted to dust: {uni}")
        ok("galaxies: the most connected node is the core; a tie splits the galaxy per hub")

        kb_dir = os.path.join(target, ".claude", "kb")
        made = [f for f in ("README.md", "log.md", "STATUS.md", ".kb.json")
                if os.path.isfile(os.path.join(kb_dir, f))]
        check(len(made) == 4, f"setup.py did not create the knowledge base at {kb_dir}: {made}")
        ok("setup.py creates the knowledge base (memory contract layout) at install")

        sub = os.path.join(target, "app")
        p = subprocess.run([sys.executable, os.path.join(SRC, "setup.py"), sub, "--no-launcher",
                            "--no-build", "--python", sys.executable], env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        check(p.returncode == 2 and "already covered by Matrix" in p.stderr
              and not os.path.exists(os.path.join(sub, ".claude")),
              f"setup.py on a covered subfolder: exit {p.returncode}\n{p.stdout}{p.stderr}")
        run([os.path.join(SRC, "setup.py"), sub, "--force", "--dry-run", "--no-launcher",
             "--python", sys.executable], env)
        check(not os.path.exists(os.path.join(sub, ".claude")), "--dry-run wrote into the subfolder")
        ok("setup.py refuses a subfolder of an install (writes nothing); --force allows it")

        other = os.path.join(base, "other-tool")
        os.makedirs(other)
        with open(os.path.join(other, "tool.py"), "w", encoding="utf-8") as fh:
            fh.write("# someone else's code\n")
        with open(os.path.join(other, "notes.md"), "w", encoding="utf-8") as fh:
            fh.write("### [MEASURED] OTH-ER-001 - not ours\n")
        cfg_other = os.path.join(base, "cfg-other.json")
        with open(cfg_other, "w", encoding="utf-8") as fh:
            json.dump({"roots": [target], "kb": other}, fh)
        p = subprocess.run([sys.executable, os.path.join(mx, "kb.py"), "--config", cfg_other, "init"],
                           env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        run([os.path.join(mx, "kb.py"), "--config", cfg_other, "reconcile", "--apply"], env)
        check(p.returncode == 2 and "not a Matrix knowledge base" in p.stderr
              and sorted(os.listdir(other)) == ["notes.md", "tool.py"],
              f"kb.py init in another tool's folder: exit {p.returncode}, {sorted(os.listdir(other))}"
              f"\n{p.stderr}")
        ok("kb.py never moves into (or reconciles) a folder that is not a Matrix knowledge base")

        with open(os.path.join(mx, "config.json"), encoding="utf-8") as fh:
            fresh = json.load(fh)
        check(fresh.get("roots") == ["../.."] and fresh.get("memory") == "auto",
              f"setup.py wrote a machine-specific config: {fresh}")
        ok("a fresh config.json is portable (roots ../.., memory auto)")

        # a project folder copied from a Windows machine, install and all
        moved = os.path.join(base, "moved")
        make_corpus(moved)
        mdir = os.path.join(moved, ".claude", "matrix")
        os.makedirs(mdir)
        os.makedirs(os.path.join(moved, ".claude", "kb"))
        with open(os.path.join(moved, ".claude", "kb", "tool.py"), "w", encoding="utf-8") as fh:
            fh.write("# another tool\n")
        with open(os.path.join(mdir, "config.json"), "w", encoding="utf-8") as fh:
            json.dump({"title": "Matrix", "roots": [{"path": "C:/Work", "label": "work"}],
                       "memory": "C:/Users/someone/.claude/projects/C--Work/memory",
                       "ignore_paths": ["C:/Work/.claude/kb"], "out_dir": "out"}, fh)
        win = '"C:\\Work\\.venv\\Scripts\\python.exe" "C:\\Work\\.claude\\matrix\\indexer.py" --if-stale'
        other_hook = {"type": "command", "command": "echo keep-me"}
        with open(os.path.join(moved, ".claude", "settings.json"), "w", encoding="utf-8") as fh:
            json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": win}]},
                                          {"hooks": [other_hook]}]}}, fh)
        run([os.path.join(SRC, "setup.py"), moved, "--no-launcher", "--python", sys.executable], env)
        with open(os.path.join(mdir, "config.json"), encoding="utf-8") as fh:
            got = json.load(fh)
        with open(os.path.join(moved, ".claude", "settings.json"), encoding="utf-8") as fh:
            hooks = json.dumps(json.load(fh))
        check(got["roots"] == [{"path": "../..", "label": "work"}] and got["memory"] == "auto"
              and got["ignore_paths"] == ["../kb"] and got["kb"] == "../matrix-kb",
              f"copied config not rebased: {got}")
        check("C:\\\\Work" not in hooks and "keep-me" in hooks and "indexer.py" in hooks,
              f"settings.json hooks after the move: {hooks}")
        check(os.listdir(os.path.join(moved, ".claude", "kb")) == ["tool.py"]
              and os.path.isfile(os.path.join(moved, ".claude", "matrix-kb", ".kb.json"))
              and any(f.startswith("config.json.matrix-bak") for f in os.listdir(mdir)),
              "kb / backup after the move")
        with open(os.path.join(mdir, "out", "graph.json"), encoding="utf-8") as fh:
            mnodes = json.load(fh)["nodes"]
        check(any((n.get("file") or "").endswith("service.py") for n in mnodes)
              and not any("/kb/" in "/" + (n.get("file") or "") for n in mnodes),
              "the moved install does not index its project (or indexes the other tool)")
        ok("a folder copied from another machine is rebased: config, hooks, kb, graph")

        labels = json.dumps(nodes).lower()
        for want in ("monthly_sales", "sales.orders", "userservice", "architecture"):
            check(want in labels, f"graph.json has no node for {want!r}")
        ok("graph.json has the sample's functions, tables and docs")

        html_path = os.path.join(out_dir, "graph.html")
        check(os.path.isfile(html_path) and os.path.getsize(html_path) > 0, f"missing {html_path}")
        parser = Offline()
        with open(html_path, encoding="utf-8", errors="replace") as fh:
            parser.feed(fh.read())
        parser.close()
        check(not parser.bad, "graph.html loads from the network: " + ", ".join(parser.bad[:5]))
        ok("graph.html exists and is offline (no remote src/href/url())")

        sys.path.insert(0, mx)
        import combine
        pair = [("a", graph), ("b", graph)]
        merged, names, link = combine.merge(pair)
        shared = [e for e in merged["edges"] if e["rel"] == "SHARED"]
        check(shared and link[0][1] == len(shared) and len(merged["nodes"]) == 2 * len(nodes),
              f"combine: {len(shared)} SHARED edges, link {link}")
        parser = Offline()
        parser.feed(combine.render(pair))
        parser.close()
        check(not parser.bad, "combined page loads from the network: " + ", ".join(parser.bad[:5]))
        ok(f"combine.py links two universes ({len(shared)} shared names) into one offline page")

        query = os.path.join(mx, "query.py")
        found = run([query, "find", "sales"], env)
        check("sales" in found.lower(), f"query.py find sales returned nothing:\n{found}")
        ok("query.py find sales")
        stats = run([query, "stats"], env)
        m = re.search(r"nodes:\s*(\d+)\s+edges:\s*(\d+)", stats)
        check(m and int(m.group(1)) > 0 and int(m.group(2)) > 0, f"query.py stats:\n{stats}")
        ok(f"query.py stats ({m.group(0).split()[1]} nodes)")
        run([query, "explain", "UserService"], env)
        ok("query.py explain UserService")

        classes = {n.get("cls") for n in nodes}
        check(None not in classes and {"python", "sql", "docs"} <= classes,
              f"graph.json node classes (taxonomy.py): {sorted(map(str, classes))}")
        ok(f"every node has a file class ({len(classes)} classes: {', '.join(sorted(classes))})")
        by_file = {os.path.basename(n.get("file") or ""): n.get("cls") for n in nodes}
        check(".env" not in by_file and "SMOKE_SECRET_VALUE" not in open(os.path.join(out_dir, "graph.json"), encoding="utf-8").read(),
              "a .env secrets file was indexed")
        check(by_file.get(".env.example") == "config" and by_file.get("flow.mmd") == "docs",
              f".env.example / flow.mmd classed {by_file.get('.env.example')} / {by_file.get('flow.mmd')}")
        ok(".env never indexed; .env.example is config, .mmd is docs")

        kbpy = os.path.join(mx, "kb.py")
        indexer = os.path.join(mx, "indexer.py")

        def record(spec):
            p = subprocess.run([sys.executable, kbpy, "record", "--apply"], env=env, input=json.dumps(spec),
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            return p.returncode, p.stdout + p.stderr

        code, outp = record({"log": "smoke: two claims", "ops": [
            {"op": "claim", "file": "claims/models.md", "tier": "SOURCE", "title": "Order applies discounts via round_total",
             "evidence": "`app/models.py:14` - apply_discount calls round_total", "touches": ["Order"]},
            {"op": "claim", "tier": "INFERRED", "title": "the README describes the architecture page",
             "falsified_by": "README without a link to architecture", "evidence": "`README.md`"}]})
        check(code == 0 and "KB WRITE-BACK (applied)" in outp, f"kb.py record:\n{outp}")
        ids = re.findall(r"([A-Z]{2,4}-KB-\d{4}) \[", outp)
        check(len(ids) == 2, f"kb.py record ids: {ids}\n{outp}")
        code, outp = record({"log": "smoke: twin", "ops": [
            {"op": "claim", "tier": "INFERRED", "title": "The README describes the architecture page.", "falsified_by": "x"}]})
        check(code != 0 and "twin" in outp, f"kb.py accepted a twin claim:\n{outp}")
        code, outp = record({"log": "smoke: supersede", "ops": [
            {"op": "claim", "file": "claims/models.md", "tier": "SOURCE", "title": "Order.apply_discount rounds the discounted total",
             "evidence": "`app/models.py:14`", "supersedes": [ids[0]]}]})
        check(code == 0 and f"{ids[0]} -> RETRACTED" in outp, f"kb.py supersede:\n{outp}")
        ok("kb.py records claims, refuses a twin, retracts what a new claim supersedes")

        with open(os.path.join(target, "README.md"), "a", encoding="utf-8") as fh:
            fh.write("\nChanged after the claim was recorded.\n")
        built = run([indexer, "--quiet"], env)
        check("stale" in built and ids[1] in built, f"indexer did not flag {ids[1]} stale:\n{built}")
        with open(os.path.join(out_dir, "graph.json"), encoding="utf-8") as fh:
            g2 = {n["id"]: n for n in json.load(fh)["nodes"]}
        check(g2.get("claim:" + ids[0], {}).get("tier") == "RETRACTED" and g2.get("claim:" + ids[1]),
              f"graph claims: {[(k, v.get('tier')) for k, v in g2.items() if k.startswith('claim:')]}")
        again = run([kbpy, "reconcile", "--apply", "--quiet"], env)
        check("nothing to reconcile" in again, f"reconcile is not idempotent:\n{again}")
        ok("indexer reconciles the KB (stale flag), claims reach the graph with their tiers")

        listing = run([os.path.join(mx, "scopes.py"), "list"], env)
        reg = os.path.join(env["MATRIX_HOME"], "scopes.json")
        check(os.path.isfile(reg), f"no registry at {reg}")
        with open(reg, encoding="utf-8") as fh:
            scopes = json.load(fh).get("scopes") or []
        same = lambda p: os.path.normcase(os.path.realpath(p))   # noqa: E731
        home = [s for s in scopes if s.get("kind") == "home" and same(s.get("root", "")) == same(target)]
        check(home, f"registry has no home universe for {target}: {scopes}")
        check(home[0]["id"] in listing, f"scopes.py list does not show {home[0]['id']}:\n{listing}")
        ok(f"scopes.py list ({len(scopes)} universe(s) in the sandboxed registry)")
    except Fail as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        print(f"(temp folder kept: {base})", file=sys.stderr)
        return 1
    except Exception:
        import traceback
        traceback.print_exc()
        print(f"(temp folder kept: {base})", file=sys.stderr)
        return 1
    if args.keep:
        print(f"kept {base}")
    else:
        shutil.rmtree(base, ignore_errors=True)
    print(f"smoke: {steps} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
