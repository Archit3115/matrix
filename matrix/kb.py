"""Matrix knowledge base: the one write path for findings. Stdlib only.

The contract is docs/MEMORY-CONTRACT.md. In short: every durable finding is a
claim with a tier and a citation; it is recorded in the same turn it was found,
without being asked; a claim is never deleted, only retracted (and the retraction
says what replaced it); and every write prints its diff, checks its guards, backs
the files up and writes all or nothing, then appends one log line and
regenerates STATUS.md.

Layout (the "kb" folder in the config; default <target>/.claude/kb):

    claims/<subject>.md       claims, one "### [TIER] ID - claim" section each
    claims/99-retractions.md  the retraction ledger (ids ...-R0001)
    log.md                    append-only: one line per write
    STATUS.md                 GENERATED: counts, next ids, stale and retracted claims
    .kb.json                  id prefix + evidence fingerprints (generated)
    .kb_backups/<utc>/        every file as it was before each write

Commands:

    kb.py init                                  create the layout
    kb.py record [--spec F | -] [--apply]       one write: {"log": ..., "ops": [...]}
    kb.py reconcile [--apply] [--quiet]         automatic upkeep (the indexer runs it)
    kb.py status [--write]                      counts, next ids, stale claims
    kb.py find <words> [--tier T]               claims, RETRACTED first

Ops in a record spec:

    {"op": "claim", "file": "claims/auth.md", "tier": "SOURCE", "title": "...",
     "evidence": "`src/auth.py:42` - what it says", "touches": ["UserService"],
     "supersedes": ["MX-KB-0003"], "falsified_by": "... (INFERRED only)"}
        -> the next free id; every superseded claim is retracted in the same write
    {"op": "retract", "id": ID, "reason": "...", "evidence": "...", "replaced_by": ID?}
    {"op": "confirm", "id": ID, "evidence": "..."}     re-checked: clears STALE
    {"op": "amend",   "id": ID, "tier": T?, "text": "..."?}
    {"op": "append" | "new", "path": P, "text": T}
    {"op": "replace", "path": P, "old": A, "new": B}  (A exactly once)

Without --apply nothing is written (a dry run that still prints every diff).
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone

import mxconfig

TIERS = ("MEASURED", "SOURCE", "INFERRED", "EXTERNAL", "RETRACTED")
HEAD = re.compile(r"(?m)^(#{2,4})[ \t]*\[([A-Z-]+)\][ \t]*([A-Z]{2,4}-[A-Z]{2,4}-[A-Z0-9]+)"
                  r"[ \t]*[-—–]+[ \t]*(.+?)[ \t]*$")
REF = re.compile(r"[A-Z]{2,4}-[A-Z]{2,4}-[A-Z0-9]+")
CITE = re.compile(r"`([^`\s]+?\.[A-Za-z0-9_]+|[^`\s]*/(?:Dockerfile|Makefile)[^`\s]*)"
                  r"(?::(\d+)(?:-\d+)?)?`")
FENCE = re.compile(r"(?s)```.*?```")
LEDGER = "claims/99-retractions.md"
DEFAULT_FILE = "claims/findings.md"


class Refused(Exception):
    """A guard refused the write. Nothing was written."""


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# --------------------------------------------------------------------------
# reading the KB
# --------------------------------------------------------------------------

class KB:
    def __init__(self, cfg):
        self.cfg = cfg
        if not cfg.get("kb"):
            raise Refused("no knowledge base configured (\"kb\": false in the config)")
        self.root = cfg["kb"]
        self.memory = cfg.get("memory")
        self.meta_path = os.path.join(self.root, ".kb.json")
        self.meta = {}
        if os.path.isfile(self.meta_path):
            with open(self.meta_path, encoding="utf-8") as fh:
                self.meta = json.load(fh)
        self.meta.setdefault("prefix", default_prefix(cfg))
        self.meta.setdefault("evidence", {})

    # paths -----------------------------------------------------------------
    def resolve(self, rel):
        """A writable .md path: under the KB, or a memory note. Refuses anything else."""
        rel = rel.replace("\\", "/").lstrip("/")
        if rel.startswith("memory/") and self.memory:
            base, sub = self.memory, rel[len("memory/"):]
        else:
            base, sub = self.root, rel
        full = os.path.normpath(os.path.join(base, sub))
        if not full.startswith(os.path.normpath(base) + os.sep):
            raise Refused(f"{rel}: outside the knowledge base")
        if not full.endswith(".md") or os.path.basename(full) == "STATUS.md":
            raise Refused(f"{rel}: only .md files are written, and STATUS.md is generated")
        if ".kb_backups" in full.split(os.sep):
            raise Refused(f"{rel}: backups are never written")
        return full

    def rel(self, full):
        return os.path.relpath(full, self.root).replace("\\", "/")

    def files(self):
        out = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for n in sorted(filenames):
                if n.endswith(".md") and n != "STATUS.md":
                    out.append(os.path.join(dirpath, n))
        return out

    # claims ----------------------------------------------------------------
    def claims(self, texts=None):
        """[{id, tier, title, file, line, start, end, body}] over every KB file."""
        out = []
        for full in self.files() if texts is None else sorted(texts):
            text = texts[full] if texts is not None else read(full)
            out.extend(parse(text, full))
        return out

    def next_ids(self, claims):
        p = self.meta["prefix"]
        nums, rnums = [0], [0]
        for c in claims:
            m = re.fullmatch(re.escape(p) + r"-KB-(R?)(\d+)", c["id"])
            if m:
                (rnums if m.group(1) else nums).append(int(m.group(2)))
        return f"{p}-KB-{max(nums) + 1:04d}", f"{p}-KB-R{max(rnums) + 1:04d}"

    def evidence_files(self, body):
        """Existing files a claim cites (`path` or `path:line`), resolved against the roots."""
        found = {}
        for m in CITE.finditer(body):
            p = m.group(1)
            for base in [r["path"] for r in self.cfg["roots"]] + [self.root]:
                full = p if os.path.isabs(p) else os.path.normpath(os.path.join(base, p))
                if os.path.isfile(full):
                    found[p] = full
                    break
        return found


def default_prefix(cfg):
    name = os.path.basename(cfg["roots"][0]["path"]) if cfg.get("roots") else ""
    letters = re.sub(r"[^A-Za-z]", "", name).upper()
    return letters[:4] if len(letters) >= 2 else "MX"


def read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def parse(text, full):
    scan = FENCE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    heads = list(HEAD.finditer(scan))
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        # a claim also ends at the next heading of the same or a higher level
        nxt = re.compile(r"(?m)^#{1,%d}[ \t]" % len(m.group(1))).search(scan, m.end(), end)
        end = nxt.start() if nxt else end
        out.append({"id": m.group(3), "tier": m.group(2), "title": m.group(4), "file": full,
                    "line": text.count("\n", 0, m.start()) + 1, "start": m.start(),
                    "hend": m.end(), "end": end, "body": text[m.end():end]})
    return out


def norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


# --------------------------------------------------------------------------
# a write: ops -> new file texts -> guards -> diff -> backup -> write -> log
# --------------------------------------------------------------------------

class Write:
    def __init__(self, kb, origin="agent"):
        self.kb = kb
        self.origin = origin   # who writes: the log line and new claims' **Origin:**
        self.texts = {}        # full path -> new text
        self.orig = {}         # full path -> old text (None = new file)
        self.ids = []          # ids written (for the report)
        self.fingerprint = {}  # claim id -> {cited path: sha} to store after the write

    def get(self, full):
        if full not in self.texts:
            self.orig[full] = read(full)
            self.texts[full] = self.orig[full] if self.orig[full] is not None else ""
        return self.texts[full]

    def put(self, full, text):
        self.get(full)
        self.texts[full] = text

    def all_claims(self):
        texts = {f: read(f) for f in self.kb.files()}
        texts.update({f: t for f, t in self.texts.items() if f.startswith(self.kb.root)})
        return self.kb.claims({f: t for f, t in texts.items() if t is not None})

    def find(self, cid):
        hits = [c for c in self.all_claims() if c["id"] == cid]
        if not hits:
            raise Refused(f"{cid}: no such claim")
        return hits[0]

    # ops -------------------------------------------------------------------
    def op(self, o):
        kind = o.get("op")
        fn = getattr(self, "op_" + str(kind), None)
        if fn is None:
            raise Refused(f"unknown op {kind!r}")
        fn(o)

    def op_append(self, o):
        full = self.kb.resolve(o["path"])
        cur = self.get(full)
        add = o["text"].strip("\n")
        self.put(full, (cur.rstrip("\n") + "\n\n" if cur.strip() else "") + add + "\n")

    def op_new(self, o):
        full = self.kb.resolve(o["path"])
        if self.get(full) or self.orig.get(full) is not None:
            raise Refused(f"{o['path']}: exists (use append)")
        self.put(full, o["text"].strip("\n") + "\n")

    def op_replace(self, o):
        full = self.kb.resolve(o["path"])
        cur = self.get(full)
        n = cur.count(o["old"])
        if n != 1:
            raise Refused(f"{o['path']}: the old text occurs {n} times (must be exactly once)")
        self.put(full, cur.replace(o["old"], o["new"]))

    def op_amend(self, o):
        c = self.find(o["id"])
        cur = self.get(c["file"])
        c = next(x for x in parse(cur, c["file"]) if x["id"] == o["id"])
        tier = o.get("tier")
        head = cur[c["start"]:c["hend"]]
        if tier:
            if tier not in TIERS:
                raise Refused(f"tier {tier!r} is not one of {', '.join(TIERS)}")
            head = re.sub(r"\[[A-Z-]+\]", f"[{tier}]", head, count=1)
        body = cur[c["hend"]:c["end"]]
        if o.get("text"):
            body = body.rstrip("\n") + "\n" + o["text"].strip("\n") + "\n\n"
        self.put(c["file"], cur[:c["start"]] + head + body + cur[c["end"]:])

    def op_claim(self, o):
        tier = o.get("tier", "INFERRED")
        if tier not in TIERS or tier == "RETRACTED":
            raise Refused(f"a new claim's tier must be one of MEASURED, SOURCE, INFERRED, EXTERNAL (got {tier!r})")
        title = " ".join(str(o.get("title", "")).split())
        if len(title) < 8:
            raise Refused("a claim needs a one-line title stated as a fact")
        if tier in ("MEASURED", "SOURCE", "EXTERNAL") and not o.get("evidence"):
            raise Refused(f"a {tier} claim needs evidence (cite `path:line`, the result, or the document)")
        if tier == "INFERRED" and not o.get("falsified_by"):
            raise Refused("an INFERRED claim needs falsified_by: what would prove it wrong")
        claims = self.all_claims()
        twin = [c for c in claims if c["tier"] != "RETRACTED" and norm_title(c["title"]) == norm_title(title)]
        if twin:
            raise Refused(f"twin of {twin[0]['id']} ({self.kb.rel(twin[0]['file'])}:{twin[0]['line']}): "
                          "amend or confirm that claim instead")
        cid = o.get("id") or self.kb.next_ids(claims)[0]
        if any(c["id"] == cid for c in claims):
            raise Refused(f"{cid}: id already used (ids are never reused)")
        sup = [s for s in o.get("supersedes") or [] if s]
        lines = [f"### [{tier}] {cid} — {title}",
                 f"**Origin:** {o.get('origin', self.origin)}, {today()}"]
        if o.get("evidence"):
            lines.append(f"**Evidence:** {o['evidence']}")
        if o.get("falsified_by"):
            lines.append(f"**Falsified by:** {o['falsified_by']}")
        if o.get("touches"):
            lines.append("**Touches:** " + ", ".join(f"[[{t}]]" for t in o["touches"]))
        if sup:
            lines.append("**Supersedes:** " + ", ".join(sup))
        self.op_append({"path": o.get("file") or DEFAULT_FILE, "text": "\n".join(lines)})
        self.ids.append(f"{cid} [{tier}] {o.get('file') or DEFAULT_FILE}")
        self.fingerprint[cid] = {p: sha(f) for p, f in self.kb.evidence_files(o.get("evidence") or "").items()}
        for old in sup:
            self.op_retract({"id": old, "replaced_by": cid,
                             "reason": f"superseded by {cid}", "evidence": o.get("evidence", "")})

    def op_retract(self, o):
        c = self.find(o["id"])
        if c["tier"] == "RETRACTED":
            raise Refused(f"{o['id']}: already retracted")
        rid = self.kb.next_ids(self.all_claims())[1]
        by = o.get("replaced_by") or f"none - {o.get('reason', 'withdrawn')}"
        self.op_amend({"id": c["id"], "tier": "RETRACTED",
                       "text": f"**Retracted:** {today()}, {rid} - {o.get('reason', 'withdrawn')}\n**Replaced by:** {by}"})
        entry = [f"### [RETRACTED] {rid} — \"{c['title']}\"",
                 f"**Origin:** {o.get('origin', self.origin)}, {today()}",
                 f"**Asserted:** {c['tier']}, {c['id']} ({self.kb.rel(c['file'])}:{c['line']})",
                 f"**Disproved by:** {o.get('evidence') or o.get('reason', 'withdrawn')}",
                 f"**Replaced by:** {by}"]
        if o.get("lesson"):
            entry.append(f"**Lesson:** {o['lesson']}")
        ledger = os.path.join(self.kb.root, LEDGER)
        if not self.get(ledger).strip():
            self.put(ledger, LEDGER_HEAD)
        self.op_append({"path": LEDGER, "text": "\n".join(entry)})
        self.ids.append(f"{c['id']} -> RETRACTED ({rid})")

    def op_confirm(self, o):
        c = self.find(o["id"])
        if c["tier"] == "RETRACTED":
            raise Refused(f"{o['id']}: retracted claims are not confirmed; record a new claim")
        ev = o.get("evidence", "")
        self.op_amend({"id": c["id"], "text": f"**[CONFIRMED {today()}]:** {ev}".rstrip()})
        fp = self.kb.evidence_files(c["body"] + "\n" + ev)
        self.fingerprint[c["id"]] = {p: sha(f) for p, f in fp.items()}
        self.ids.append(f"{c['id']} confirmed")

    # guards + commit -------------------------------------------------------
    def check(self):
        for full, new in self.texts.items():
            old = self.orig.get(full) or ""
            before = {c["id"] for c in parse(old, full)}
            after = parse(new, full)
            lost = before - {c["id"] for c in after}
            if lost:
                raise Refused(f"{self.kb.rel(full)}: would drop claim id(s) {', '.join(sorted(lost))} "
                              "(claims are retracted, never deleted)")
            for c in after:
                if c["tier"] not in TIERS:
                    raise Refused(f"{c['id']}: tier [{c['tier']}] is not one of {', '.join(TIERS)}")
        before, after = {}, {}
        for c in self.kb.claims():
            before[c["id"]] = before.get(c["id"], 0) + 1
        for c in self.all_claims():
            after[c["id"]] = after.get(c["id"], 0) + 1
        dupes = sorted(i for i, n in after.items() if n > 1 and n > before.get(i, 0))
        if dupes:
            raise Refused(f"duplicate id(s): {', '.join(dupes)} (ids are never reused)")

    def diff(self):
        out = []
        for full in sorted(self.texts):
            old, new = self.orig.get(full) or "", self.texts[full]
            if old != new:
                name = self.kb.rel(full) if full.startswith(self.kb.root) else full
                out.extend(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                                f"a/{name}", f"b/{name}"))
        return "".join(out)

    def commit(self, log):
        changed = [f for f in self.texts if (self.orig.get(f) or "") != self.texts[f]]
        if not changed:
            return []
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        bdir = os.path.join(self.kb.root, ".kb_backups", stamp)
        done = []
        try:
            for full in changed:
                if self.orig.get(full) is not None:
                    dst = os.path.join(bdir, os.path.relpath(full, self.kb.root)
                                       if full.startswith(self.kb.root) else "memory/" + os.path.basename(full))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(full, dst)
            for full in changed:
                os.makedirs(os.path.dirname(full), exist_ok=True)
                tmp = f"{full}.{os.getpid()}.tmp"
                with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(self.texts[full])
                os.replace(tmp, full)
                done.append(full)
        except OSError:
            for full in done:                         # roll back what was written
                if self.orig.get(full) is None:
                    os.remove(full)
                else:
                    with open(full, "w", encoding="utf-8", newline="\n") as fh:
                        fh.write(self.orig[full])
            raise
        logp = os.path.join(self.kb.root, "log.md")
        cur = read(logp) or LOG_HEAD
        with open(logp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(cur.rstrip("\n") + f"\n- {today()} ({self.origin}): {log}\n")
        for cid, fp in self.fingerprint.items():
            self.kb.meta["evidence"][cid] = {"files": fp, "flagged": {}}
        save_meta(self.kb)
        write_status(self.kb)
        return changed


LOG_HEAD = "# Knowledge base log\n\nAppend-only, newest last. One line per write (kb.py).\n"
LEDGER_HEAD = ("# Retraction ledger\n\nEvery claim that was asserted and later disproved, superseded or withdrawn.\n"
               "Kept in full: a retraction is evidence about how this project misleads.\n")
README = """# Knowledge base

Findings about this project, kept by Matrix (`kb.py`) under the memory contract
(Matrix `docs/MEMORY-CONTRACT.md`). Every claim has a tier and a citation, is
recorded in the turn it was found, and is retracted - never deleted - when it
stops being true. `STATUS.md` is generated: read it first.

| Path | What |
|---|---|
| `claims/<subject>.md` | claims, one `### [TIER] ID - claim` section each |
| `claims/99-retractions.md` | the retraction ledger |
| `log.md` | one line per write, newest last |
| `STATUS.md` | generated: counts, next ids, claims to re-check |
"""


def save_meta(kb):
    os.makedirs(kb.root, exist_ok=True)
    tmp = kb.meta_path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(kb.meta, fh, indent=1, sort_keys=True)
    os.replace(tmp, kb.meta_path)


# what a knowledge base folder may hold before it has .kb.json (an older layout)
KB_ENTRIES = {"README.md", "log.md", "STATUS.md", "claims", ".kb_backups"}


def foreign_entries(kb):
    """Entries that make kb.root someone else's folder: [] when it is (or can become)
    a Matrix knowledge base - missing, has .kb.json, or holds only KB files."""
    if not os.path.isdir(kb.root) or os.path.exists(kb.meta_path):
        return []
    return sorted(e for e in os.listdir(kb.root)
                  if e not in KB_ENTRIES and e not in (".DS_Store", "Thumbs.db"))


def init(kb):
    # never move into a folder that is not a knowledge base (another tool's .claude/kb):
    # a folder with other content and no .kb.json is refused, and nothing is written
    foreign = foreign_entries(kb)
    if foreign:
        raise Refused(f"{kb.root} already holds other files ({', '.join(foreign[:5])}"
                      f"{', ...' if len(foreign) > 5 else ''}) and is not a Matrix knowledge "
                      f'base; set "kb" in config.json to another folder (or false)')
    made = []
    for rel, text in (("README.md", README), ("log.md", LOG_HEAD), (LEDGER, LEDGER_HEAD),
                      (DEFAULT_FILE, "# Findings\n\nClaims with no better subject file.\n")):
        full = os.path.join(kb.root, rel)
        if not os.path.exists(full):
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            made.append(rel)
    save_meta(kb)
    write_status(kb)
    return made


def record(cfg, spec, apply=False, quiet=False, origin=None):
    """One write. spec = {"log": str, "ops": [op, ...]}. Returns the report text."""
    kb = KB(cfg)
    origin = origin or "agent"
    if apply and not os.path.exists(kb.meta_path):
        init(kb)
    if not (spec.get("log") or "").strip():
        raise Refused("every write needs a log line (\"log\")")
    w = Write(kb, origin)
    for o in spec.get("ops") or []:
        w.op(o)
    w.check()
    d = w.diff()
    if not quiet:
        print(d or "(no change)")
    if not apply:
        return "KB WRITE-BACK (dry run): nothing written"
    w.commit(spec["log"].strip())
    rep = ["KB WRITE-BACK (applied)"] + [f"  - {x}" for x in w.ids] + \
          [f"  log: - {today()} ({origin}): {spec['log'].strip()}"]
    return "\n".join(rep)


# --------------------------------------------------------------------------
# reconcile: the automatic part. Runs before every index build.
# --------------------------------------------------------------------------

def reconcile(cfg, apply=True, quiet=True):
    """Retract what has been superseded or lost its source; flag what went stale.

    1. a live claim names X in **Supersedes:** and X is not retracted -> retract X
    2. a live claim cites a file that no longer exists -> retract it
    3. a live claim cites a file whose content changed since it was recorded or
       confirmed -> one **[STALE date]** line (once per change); STATUS lists it
    4. a live claim with no fingerprint yet -> fingerprint its cited files now
    Returns a list of one-line actions (empty when nothing changed)."""
    kb = KB(cfg)
    if not os.path.isdir(kb.root) or foreign_entries(kb):   # not ours: never touch it
        return []
    w = Write(kb, "matrix reconcile")
    acts = []
    claims = w.all_claims()
    live = {c["id"]: c for c in claims if c["tier"] != "RETRACTED"}
    for c in list(live.values()):
        for line in re.findall(r"(?im)^\*\*Supersedes:\*\*\s*(.+)$", c["body"]):
            for old in REF.findall(line):
                if old in live and old != c["id"]:
                    w.op_retract({"id": old, "replaced_by": c["id"],
                                  "reason": f"superseded by {c['id']}"})
                    live.pop(old)
                    acts.append(f"{old} retracted: superseded by {c['id']}")
    meta = kb.meta["evidence"]
    for cid, c in live.items():
        rec = meta.get(cid)
        cited = {m.group(1) for m in CITE.finditer(c["body"])}
        if rec is None:
            fp = kb.evidence_files(c["body"])
            if fp:
                meta[cid] = {"files": {p: sha(f) for p, f in fp.items()}, "flagged": {}}
            continue
        for p, h in rec["files"].items():
            full = kb.evidence_files(f"`{p}`").get(p)
            if full is None:
                if p in cited:
                    w.op_retract({"id": cid,
                                  "reason": f"cited source `{p}` no longer exists"})
                    acts.append(f"{cid} retracted: `{p}` no longer exists")
                    break
                continue
            now = sha(full)
            if now != h and rec["flagged"].get(p) != now:
                w.op_amend({"id": cid, "text": f"**[STALE {today()}]:** `{p}` changed since this claim was "
                                               "recorded; re-check it, then confirm, amend or retract."})
                rec["flagged"][p] = now
                acts.append(f"{cid} stale: `{p}` changed")
    if not acts:
        if apply:
            save_meta(kb)        # first-seen fingerprints
        return []
    w.check()
    if not quiet:
        print(w.diff())
    if apply:
        w.commit("reconcile: " + "; ".join(acts))
    return acts


# --------------------------------------------------------------------------
# status + find
# --------------------------------------------------------------------------

def stale_ids(kb, claims):
    out = []
    for c in claims:
        if c["tier"] == "RETRACTED":
            continue
        stale = [m.start() for m in re.finditer(r"\*\*\[STALE ", c["body"])]
        conf = [m.start() for m in re.finditer(r"\*\*\[CONFIRMED ", c["body"])]
        if stale and (not conf or max(conf) < max(stale)):
            out.append(c)
    return out


def status_text(kb):
    claims = kb.claims()
    by_file = {}
    for c in claims:
        by_file.setdefault(kb.rel(c["file"]), {}).setdefault(c["tier"], 0)
        by_file[kb.rel(c["file"])][c["tier"]] += 1
    nid, nrid = kb.next_ids(claims)
    stale = stale_ids(kb, claims)
    log = [l for l in (read(os.path.join(kb.root, "log.md")) or "").splitlines() if l.startswith("- ")]
    lines = ["# KB status", "",
             f"GENERATED by `kb.py` at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. "
             "Do not edit by hand.", "",
             f"Claims: **{sum(1 for c in claims if c['tier'] != 'RETRACTED' and '-KB-R' not in c['id'])}** live, "
             f"**{sum(1 for c in claims if c['tier'] == 'RETRACTED' and '-KB-R' not in c['id'])}** retracted, "
             f"**{len(stale)}** to re-check. Next ids: `{nid}`, `{nrid}`.", "",
             "| file | " + " | ".join(TIERS) + " | total |", "|---|" + "---|" * (len(TIERS) + 1)]
    for f in sorted(by_file):
        row = by_file[f]
        lines.append(f"| {f} | " + " | ".join(str(row.get(t, 0)) for t in TIERS) + f" | {sum(row.values())} |")
    lines += ["", "## Re-check (STALE: a cited file changed)", ""]
    lines += [f"- {c['id']} [{c['tier']}] {kb.rel(c['file'])}:{c['line']} - {c['title']}" for c in stale] or ["- none"]
    lines += ["", "## Last writes", ""] + (log[-10:] or ["- none"])
    return "\n".join(lines) + "\n"


def write_status(kb):
    os.makedirs(kb.root, exist_ok=True)
    with open(os.path.join(kb.root, "STATUS.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(status_text(kb))


def find(cfg, words, tier=None, limit=20):
    kb = KB(cfg)
    if not os.path.isdir(kb.root):
        return []
    ws = [w.lower() for w in words]
    hits = [c for c in kb.claims()
            if all(w in (c["id"] + " " + c["title"] + " " + c["body"]).lower() for w in ws)
            and (not tier or c["tier"] == tier)]
    order = {t: i for i, t in enumerate(("RETRACTED",) + TIERS[:-1])}
    hits.sort(key=lambda c: (order.get(c["tier"], 9), c["id"]))
    return hits[:limit]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Matrix knowledge base: record, reconcile, status, find.")
    ap.add_argument("--config", help="config file (default: <install>/config.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    r = sub.add_parser("record")
    r.add_argument("--spec", default="-", help="JSON spec file, or - for stdin (default)")
    r.add_argument("--apply", action="store_true")
    r.add_argument("--origin", help="who is writing (default: agent)")
    c = sub.add_parser("reconcile")
    c.add_argument("--apply", action="store_true")
    c.add_argument("--quiet", action="store_true")
    s = sub.add_parser("status")
    s.add_argument("--write", action="store_true")
    f = sub.add_parser("find")
    f.add_argument("words", nargs="+")
    f.add_argument("--tier", choices=TIERS)
    f.add_argument("-l", type=int, default=20)
    args = ap.parse_args(argv)
    cfg = mxconfig.load(args.config)
    try:
        if args.cmd == "init":
            kb = KB(cfg)
            made = init(kb)
            print(f"kb: {kb.root} (prefix {kb.meta['prefix']})" + (f"; created {', '.join(made)}" if made else ""))
        elif args.cmd == "record":
            raw = sys.stdin.read() if args.spec == "-" else open(args.spec, encoding="utf-8").read()
            print(record(cfg, json.loads(raw), apply=args.apply, origin=args.origin))
        elif args.cmd == "reconcile":
            acts = reconcile(cfg, apply=args.apply, quiet=args.quiet)
            print("\n".join(acts) if acts else "kb: nothing to reconcile")
        elif args.cmd == "status":
            kb = KB(cfg)
            if not os.path.isdir(kb.root):
                print(f"kb: none yet at {kb.root} (kb.py init)")
                return 0
            if args.write:
                write_status(kb)
            print(status_text(kb))
        elif args.cmd == "find":
            kb = KB(cfg)
            for c in find(cfg, args.words, args.tier, args.l):
                print(f"[{c['tier']}] {c['id']} - {c['title']}  ({kb.rel(c['file'])}:{c['line']})")
    except Refused as exc:
        print(f"KB WRITE-BACK FAILED: {exc} (nothing written)", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
