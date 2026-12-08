"""Matrix configuration: one dict shared by every script.

Resolution: an explicit path (the `--config` flag) else <install>/config.json
else the built-in defaults below. Matrix installs at <target>/.claude/matrix,
so the default root is <target>. Relative paths resolve against the config
file's directory (the install dir when there is no file).

    roots        [{"path", "label"}] or bare path strings (label = folder name)
    memory       optional notes dir, indexed as root "memory" (memory nodes); "auto" =
                 Claude Code's memory folder for this project on this machine
    ignore_paths folders (not names) never walked; out_dir and the install
                 dir (this folder) always are, whatever the config says
    data_dirs    walked for source/doc files only; big/data files -> dataset
    out_dir      generated graph, wiki, search.db, graph.html
    adf_json     parse *.json as Azure Data Factory / Synapse artifacts
    claims       parse "### [TIER] ABC-DEF-001 - ..." claim headings
    all_files    add a node for every file Matrix does not parse (classified by
                 taxonomy.py, so the whole folder appears in the universe)
    kb           the knowledge base Matrix writes findings to (kb.py; see
                 docs/MEMORY-CONTRACT.md); indexed like any other root
    title        browser title of graph.html
    max_files    a build from scratch refuses to start when the roots hold
                 more files than this (0 = no cap; indexer --force overrides)
    embed_scopes graph.html lists every registered universe (name, root,
                 install, python) for the Multiverse switcher; false keeps
                 only this one
"""

from __future__ import annotations

import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.dirname(os.path.dirname(HERE))

DEFAULTS = {
    "roots": [TARGET],
    "memory": None,
    "ignore_dirs": [
        ".venv", "venv", "typings", "node_modules", ".git", "__pycache__",
        ".mypy_cache", ".pytest_cache", ".ipynb_checkpoints", ".databricks",
        ".vscode", "dist", "build", ".egg-info", ".kb_backups",
    ],
    "ignore_globs": ["*.min.js", "*.lock", "*.log", ".kb.json", ".DS_Store", "*.matrix-bak",
                     # secrets files: never listed, not even by name (.env.example still is)
                     ".env", ".env.local", ".env.*.local", ".env.production",
                     ".env.development", ".env.staging", ".env.test"],
    "ignore_paths": [],
    "data_dirs": [],
    "data_exts": [".csv", ".parquet", ".xlsx", ".xls", ".zip", ".7z", ".gz",
                  ".pptx", ".docx", ".bak", ".png", ".jpg", ".jpeg", ".gif",
                  ".webp", ".svg", ".pdf"],
    "max_file_bytes": 2000000,
    "adf_json": False,
    "claims": True,
    "all_files": True,
    "kb": None,
    "out_dir": "out",
    "title": "Matrix",
    "max_files": 60000,
    "embed_scopes": True,
}


def project_of(install):
    """The project folder of an install at <project>/.claude/matrix, else None."""
    parts = os.path.normpath(install).replace("\\", "/").rstrip("/").split("/")
    if len(parts) > 2 and parts[-1].lower() == "matrix" and parts[-2].lower() == ".claude":
        return "/".join(parts[:-2]) or "/"
    return None


def find_memory(target):
    """Claude Code's per-project memory folder for target on this machine, if it exists."""
    if not target:
        return None
    base = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    want = {re.sub(r"[:\\/]", "-", target).lower(),
            re.sub(r"[^A-Za-z0-9]", "-", target).lower()}
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None
    for name in names:
        mem = os.path.join(base, name, "memory")
        if name.lower() in want and os.path.isdir(mem):
            return mem
    return None


def load(path=None):
    """Config dict with absolute, forward-slash paths and every key present.
    `_path` is the file it came from (None = defaults), so callers can hand
    the same config on to another script."""
    if path is None and os.path.isfile(os.path.join(HERE, "config.json")):
        path = os.path.join(HERE, "config.json")
    cfg = dict(DEFAULTS)
    base = HERE
    if path:
        path = os.path.abspath(path)
        with open(path, encoding="utf-8-sig") as fh:   # tolerate a BOM
            cfg.update(json.load(fh))
        base = os.path.dirname(path)

    def absp(p):
        return os.path.normpath(os.path.join(base, os.path.expanduser(p))).replace("\\", "/")

    roots = []
    for r in cfg["roots"]:
        r = {"path": r} if isinstance(r, str) else dict(r)
        r["path"] = absp(r["path"])
        r.setdefault("label", os.path.basename(r["path"]).lower() or "root")
        roots.append(r)
    # "auto": Claude Code's memory folder for this project on this machine (portable)
    if cfg.get("memory") == "auto":
        cfg["memory"] = find_memory(project_of(base))
    if cfg.get("memory"):
        cfg["memory"] = absp(cfg["memory"])
        if not any(r["label"] == "memory" for r in roots):
            roots.append({"path": cfg["memory"], "label": "memory"})
    # the knowledge base (kb.py): default <target>/.claude/kb, false = none. It is
    # indexed like any root, so findings are in the graph the turn they are written.
    kb = cfg.get("kb")
    if kb is None:
        kb = os.path.join(os.path.dirname(HERE), "kb")
    cfg["kb"] = absp(kb) if kb else None
    if cfg["kb"] and not any(cfg["kb"].lower() == r["path"].lower()
                             or cfg["kb"].lower().startswith(r["path"].lower().rstrip("/") + "/")
                             for r in roots):
        roots.append({"path": cfg["kb"], "label": "kb"})
    cfg["roots"] = roots
    cfg["data_dirs"] = [absp(d) for d in cfg["data_dirs"]]
    # Matrix never indexes its own code: the install dir is always ignored,
    # under both its given and resolved (long-name) spellings.
    ign = [absp(d) for d in cfg["ignore_paths"]]
    for d in (HERE, os.path.realpath(HERE)):
        d = absp(d)
        if d.lower() not in (i.lower() for i in ign):
            ign.append(d)
    cfg["ignore_paths"] = ign
    cfg["out_dir"] = absp(cfg["out_dir"])
    cfg["_path"] = path
    return cfg


def argv(cfg):
    """The `--config` argument that reproduces cfg in a child script."""
    return ["--config", cfg["_path"]] if cfg.get("_path") else []
