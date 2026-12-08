# The Matrix memory contract

How an agent working in a Matrix-indexed folder keeps what it learns. The graph
(`indexer.py`) knows what the files **say**. The knowledge base (`kb.py`) holds
what the agent **found out**: a measured result, a rule read in the source, an
inference with its falsifier, and every one of those that later turned out to be
wrong. This contract is the set of rules that keeps that store current without
anyone having to ask for it.

Every rule has an id. Cite it ("you skipped W1").

```mermaid
flowchart LR
  turn(["agent turn"]) -->|"settles something durable"| rec["kb.py record --apply<br/>one JSON spec"]
  rec --> guards{"guards<br/>tier, evidence, twin,<br/>no dropped id, path"}
  guards -->|"refused"| none["nothing written<br/>KB WRITE-BACK FAILED"]
  guards -->|"ok"| write["diff printed<br/>backup to .kb_backups<br/>all or nothing"]
  write --> log["log.md line<br/>STATUS.md regenerated"]
  stop(["Stop hook, every turn"]) --> idx["indexer.py --if-stale"]
  idx --> recon["kb.reconcile<br/>supersede, lost source, stale"]
  recon --> write
  log --> idx
  idx --> graph[("graph: claims are nodes,<br/>SUPERSEDES edges,<br/>tier on every claim")]
  start(["session start"]) --> brief["session_brief.py<br/>live / retracted / re-check"]
  brief --> turn
```

## Where things live

| Path | What | Written by |
|---|---|---|
| `<kb>/claims/<subject>.md` | claims, one `### [TIER] ID — claim` section each | `kb.py record` |
| `<kb>/claims/99-retractions.md` | the retraction ledger (`…-R0001`) | `kb.py` (retract, reconcile) |
| `<kb>/log.md` | one line per write, newest last | `kb.py` |
| `<kb>/STATUS.md` | counts, next free ids, claims to re-check | generated, never by hand |
| `<kb>/.kb.json` | id prefix and evidence fingerprints | generated |
| `<kb>/.kb_backups/<utc>/` | every file as it was before each write | `kb.py` |
| memory dir (`"memory"` in the config) | standing facts and working-style notes | the agent, only when told to remember |

`<kb>` is the config's `"kb"` (default `<target>/.claude/kb`; `false` turns the
knowledge base off). It is indexed like any other root, so a finding is in the
graph the turn it is written, and `query.py explain <ID>` shows what it touches.

## T — Tiers and citation

- **T1** Every claim carries exactly one tier, and the tier says *how we know*,
  never how confident anyone feels:
  `MEASURED` — a result someone ran and recorded (cite the result);
  `SOURCE` — read from a file (cite `` `path:line` ``);
  `INFERRED` — reasoned, not verified (state what would falsify it);
  `EXTERNAL` — documentation or general knowledge (say why it applies here);
  `RETRACTED` — asserted, then disproven, superseded or withdrawn.
- **T2** A tier with no citation beside it is `INFERRED`, whatever label it wears.
- **T3** Torn between two tiers: use the weaker.
- **T4** Never assign `MEASURED` to your own reasoning. Something has to have run.
- **T5** Cite a claim as id + tier + location: `ACME-KB-0012 [SOURCE] claims/auth.md:14`.
- **T6** If a `RETRACTED` claim touches the topic, say it first: what was
  believed, and what replaced it.
- **T7** If a lookup did not happen or failed, say so. Never put a plausible
  answer in its place.

## K — Retrieval (before answering from memory)

- **K1** Read `STATUS.md` at the start of a session (the session brief prints its
  headline): live claims, retractions, and what needs a re-check.
- **K2** Search before you assert: `kb.py find <words>` lists retractions first.
- **K3** A KB claim is evidence about the past. Before relying on a `SOURCE` claim
  about code, open its cited line, or say it was not re-checked.
- **K4** A new session is not a new start: the claims, measurements and
  retractions are on disk. Pull them, then work.

## W — Write-back (recording is automatic)

- **W1** **Trigger.** At the end of every turn that establishes, confirms,
  upgrades, contradicts or retracts something durable — a source reading, a
  result that was run, a resolved open question, a new general rule — record it
  in that same turn, **without being asked**.
- **W2** **Not recorded:** opinions, plans, guesses with no falsifier, and
  restatements of an existing claim (cite it instead).
- **W3** **One path.** Every write goes through `kb.py record` (or `kb.record()`):
  it prints the diff of every file, checks every guard, backs each file up and
  writes all or nothing. Never edit claim files directly, even when you can.
- **W4** **Search first.** If a claim already covers the finding, `confirm`,
  `amend` or supersede it; never write a twin. `kb.py` refuses a new claim whose
  title repeats a live one.
- **W5** **Retract, never delete.** A claim keeps its id and its text forever.
  Retraction changes its tier tag to `[RETRACTED]`, adds `**Retracted:**` and
  `**Replaced by:**`, and appends a ledger entry (`…-R<n>`: what was believed,
  what disproved it, what replaced it). `kb.py` refuses any write that drops a
  heading id.
- **W6** **Supersede in one write.** A new claim that replaces an old one names it
  in `"supersedes"`; the same write retracts the old claim and links the two
  (`SUPERSEDES` edges in the graph).
- **W7** **Upgrade, don't just add.** An `INFERRED` claim confirmed by a source
  read becomes `SOURCE` (`amend` its tier, add the evidence). A re-checked claim
  gets `confirm`, which clears its STALE flag and re-fingerprints its sources.
- **W8** **Be heavy-handed correcting the KB.** One change invalidating six claims
  means six retractions. Scope creep in an answer is a fault; in correcting the
  KB it is the point.
- **W9** **Memory notes** (the memory dir) change only when the user says to
  remember something: one fact per file, frontmatter `name` / `description` /
  `metadata.type`, one index line in `MEMORY.md`.
- **W10** **Visible.** After a write, show the `KB WRITE-BACK (applied)` block
  `kb.py` printed: every id with its tier and file, and the log line. A refused
  write shows `KB WRITE-BACK FAILED` and the reason, verbatim. Never report a
  write that did not happen.
- **W11** **Session end.** When the user wraps up ("done", "thanks"), first record
  anything durable still unrecorded, then answer.

## Z — Reconcile (the automatic redaction pass)

`indexer.py` runs `kb.reconcile` before every build, and the Stop hook runs the
indexer at the end of every turn, so this happens on every turn with no one asking.
It writes through the same path as W3 (diff, backup, log line `(matrix reconcile)`).

- **Z1** A live claim names X in `**Supersedes:**` and X is still live → X is
  retracted, replaced by the claim that superseded it.
- **Z2** A live claim cites a file (`` `path` `` or `` `path:line` ``) that no
  longer exists → the claim is retracted (`Replaced by: none — cited source …
  no longer exists`).
- **Z3** A live claim cites a file whose content changed since the claim was
  recorded or last confirmed → one `**[STALE date]:**` line on the claim, once per
  change, and the claim is listed under *Re-check* in `STATUS.md` and in the
  session brief. A change in the file is not proof the claim is wrong, so it is
  flagged, not retracted: the agent re-checks it (K3) and then confirms, amends or
  retracts it.
- **Z4** A live claim with no fingerprint yet (written before this contract, or by
  hand) has its cited files fingerprinted, so the next change is caught.
- **Z5** Reconcile is idempotent: a second run with nothing changed writes nothing.

## I — Ids and format

- **I1** Ids are permanent: never reused, renumbered or deleted.
- **I2** `kb.py` assigns them: `<PREFIX>-KB-0001` for claims and
  `<PREFIX>-KB-R0001` for ledger entries. The prefix comes from the folder name
  (2-4 letters) and is stored in `.kb.json`.
- **I3** Heading format, exactly: `### [TIER] <ID> — <one-line claim, stated as a fact>`.
  Any other tag drops the claim out of the graph.
- **I4** A claim section carries, in order: `**Origin:**` (who, date),
  `**Evidence:**` (mandatory for `MEASURED`, `SOURCE`, `EXTERNAL`),
  `**Falsified by:**` (mandatory for `INFERRED`), `**Touches:**` (`[[wikilinks]]`
  to the names it is about: they become graph edges), `**Supersedes:**`.
- **I5** Put a claim in the `claims/` file for its subject; `claims/findings.md`
  takes the rest.

## Recording, by example

```bash
"$PY" "$MX/kb.py" record --apply <<'EOF'
{"log": "auth: login validates before returning; ACME-KB-0003 superseded",
 "ops": [
  {"op": "claim", "file": "claims/auth.md", "tier": "SOURCE",
   "title": "login validates the user before returning it",
   "evidence": "`src/auth.py:42` - validate(user) runs before return",
   "touches": ["login", "validate"], "supersedes": ["ACME-KB-0003"]}
 ]}
EOF
```

prints the diff, then:

```
KB WRITE-BACK (applied)
  - ACME-KB-0007 [SOURCE] claims/auth.md
  - ACME-KB-0003 -> RETRACTED (ACME-KB-R0002)
  log: - 2026-12-08 (agent): auth: login validates before returning; ACME-KB-0003 superseded
```

Other ops: `retract` (`id`, `reason`, `evidence`, `replaced_by`), `confirm` (`id`,
`evidence`), `amend` (`id`, `tier`, `text`), and the raw `append` / `new` /
`replace` on a `.md` path under the KB (or `memory/<note>.md` for W9).
Without `--apply`, `record` is a dry run that prints the same diff.

| Command | Does |
|---|---|
| `kb.py init` | create the layout (setup runs it at install; the first `record --apply` does it too) |
| `kb.py record [--apply]` | one write from a JSON spec on stdin (or `--spec F`) |
| `kb.py reconcile [--apply]` | Z1-Z5 by hand (the indexer runs it before every build) |
| `kb.py status [--write]` | counts, next ids, the re-check list |
| `kb.py find <words> [--tier T]` | claims containing every word, retractions first |
| `indexer.py --no-kb` | build without the reconcile pass |
