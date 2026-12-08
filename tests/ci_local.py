"""Run every check Matrix has: the gate to pass before a pull request merges.

    python tests/ci_local.py [--skip-selftest]

Lint, smoke test and page self-test, in that order. The repository has no
hosted CI, so this is the check. Stdlib only: ruff and node are
used when they are on PATH and reported as skipped when they are not; the page
self-test needs Chrome, Chromium or Edge. Exits non-zero if any check failed.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def step(name, cmd):
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace")
    ok = p.returncode == 0
    print(f"{'PASS' if ok else 'FAIL'} {name} ({time.monotonic() - t0:.0f}s)", flush=True)
    if not ok:
        print((p.stdout + p.stderr).rstrip()[-4000:])
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--skip-selftest", action="store_true", help="skip the headless-browser self-test")
    args = ap.parse_args(argv)
    py = sys.executable
    results = [step("compile Python", [py, "-m", "compileall", "-q", "matrix", "tests"])]

    ruff = shutil.which("ruff")
    if ruff:
        results.append(step("ruff (ruff.toml)", [ruff, "check", "matrix", "tests"]))
    else:
        print("SKIP ruff: not on PATH (pip install ruff==0.14.0)")

    node = shutil.which("node")
    if node:
        js = sorted(glob.glob(os.path.join(REPO, "matrix", "**", "*.js"), recursive=True))
        results.append(all(step(f"node --check {os.path.relpath(f, REPO)}", [node, "--check", f]) for f in js))
    else:
        print("SKIP JavaScript syntax check: node not on PATH (the page self-test still loads every module)")

    bad = []
    for f in [os.path.join(REPO, "config.example.json")] + glob.glob(os.path.join(REPO, ".github", "rulesets", "*.json")):
        try:
            with open(f, encoding="utf-8") as fh:
                json.load(fh)
        except (OSError, ValueError) as exc:
            bad.append(f"{os.path.relpath(f, REPO)}: {exc}")
    print(("FAIL" if bad else "PASS") + " JSON is valid" + ("\n  " + "\n  ".join(bad) if bad else ""))
    results.append(not bad)

    results.append(step("smoke test", [py, "tests/smoke.py"]))
    if not args.skip_selftest:
        results.append(step("page self-test (webgl, nogl)", [py, "tests/selftest.py", "--modes", "webgl,nogl"]))

    failed = results.count(False)
    print(f"ci_local: {'all checks passed' if not failed else f'{failed} check(s) failed'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
