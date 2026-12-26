"""What the pipeline has already learned, kept where the tools can hand it to the next agent.

An agent that burns three renders finding out that an upward bubble on a tight close-up always drags
its tail down the face has discovered something the whole book needs. If that sentence only exists in
its final answer it is gone by the next page - and it usually does not even survive that, because a
long finding pasted into a final answer gets truncated on the way out.

So the finding goes in a database, and the tools that need it read it out themselves and print it on
top of their own report. Nothing has to remember to look, and no agent has to read a big file to find
out what its predecessors know.

SQLite, deliberately:

* It is one file with no server, and the tools already run in the agent's process.
* `discoveries_for` is the whole read path - one function, one query. When this becomes vector search,
  that function is what changes: the same call signature, the same block of text back, with the ranking
  done by embedding distance instead of by tags and recency. The callers never learn the difference.
* It is global, not per issue. A lesson about how the model draws hands belongs to the pipeline, not to
  one book, and keeping it in one place is what makes "this keeps happening" visible and fixable.
"""
import datetime
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from smolagents import tool

# Global on purpose: next to the code, not in the issue folder. COMIC_LEARNINGS_DB redirects it (the
# quality suite runs against its own file so a test never reads the real pipeline's lessons).
DB_PATH = Path(os.environ.get("COMIC_LEARNINGS_DB")
               or Path(__file__).resolve().parent.parent / "learnings.db")

ROLES = ("page_layout", "illustrator", "letterer", "director")
# How an agent may name its role when the name it knows is its skill's, not the manifest's.
ROLE_ALIASES = {"layout": "page_layout", "planner": "page_layout", "page": "page_layout",
                "art": "illustrator", "illustration": "illustrator", "drawing": "illustrator",
                "lettering": "letterer", "type": "letterer", "directing": "director",
                "manager": "director", "issue_director": "director"}
MAX_NOTES_PER_ROLE = 400   # past this the file is a museum; the tool says so instead of deleting
SHOW_NOTES = 6             # how many reach an agent's screen per tool call
SHOW_CHARS = 700           # and how long each of them may be
_SCHEMA = """
CREATE TABLE IF NOT EXISTS discoveries (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    role    TEXT NOT NULL,          -- who was working when it was learned: page_layout|illustrator|letterer|director
    note    TEXT NOT NULL,          -- the finding, then the move that answers it
    situation TEXT,                 -- where it showed up: "page 1 panel 3, tight close-up, bubble above"
    tags    TEXT,                   -- comma list; the tags are how a note finds the calls it applies to
    issue   TEXT,                   -- which issue folder it came from, for whoever has to judge it
    wrote_at TEXT NOT NULL,
    hits    INTEGER NOT NULL DEFAULT 0,   -- how often it has been surfaced: what earns its place here
    sig     TEXT NOT NULL           -- the note stripped to compare, so one fact is not written twice
);
CREATE UNIQUE INDEX IF NOT EXISTS one_fact_once ON discoveries(role, sig);
CREATE INDEX IF NOT EXISTS by_role_time ON discoveries(role, wrote_at DESC);
"""


@contextmanager
def _db():
    """One connection per call, closed on the way out.

    A lesson store that keeps a file handle open is a lesson store that locks its own file against the
    next process - and four agents write to it from one run. The default rollback journal is used rather
    than WAL for the same reason: one file on disk, nothing left behind when a run is interrupted.
    """
    con = sqlite3.connect(str(DB_PATH), timeout=15.0)
    try:
        con.executescript(_SCHEMA)
        yield con
        con.commit()
    finally:
        con.close()


def _sig(text: str) -> str:
    """The note reduced to what it says, so restating a fact is not a second fact."""
    return re.sub(r"[^a-z0-9 ]+", "", str(text).lower()).strip()[:400]


def record(role: str, note: str, situation: str = "", tags: str = "", issue: str = "") -> str:
    """Write one discovery down. Returns the sentence the agent should see - never raises."""
    note = " ".join(str(note).split())
    if len(note) < 20:
        return ("Nothing written: a discovery has to say what was learned AND the move that answers it,"
                " in one or two sentences. What you wrote would be noise on someone else's screen.")
    role = ROLE_ALIASES.get(str(role).strip().lower(), str(role).strip().lower())
    if role not in ROLES:
        return (f"Not written: role {role!r} is not one of {', '.join(ROLES)}. Say which job you were "
                "doing, because that decides who the finding is shown to.")
    clean = ",".join(dict.fromkeys(t.strip().lower() for t in str(tags).replace(";", ",").split(",")
                                   if t.strip()))
    try:
        with _db() as con:
            have = con.execute("SELECT id, hits FROM discoveries WHERE role=? AND sig=?",
                               (role, _sig(note))).fetchone()
            if have:
                con.execute("UPDATE discoveries SET hits=hits+1 WHERE id=?", (have[0],))
                return (f"Already on record as {role} #{have[0]} - it has reached a letterer's screen "
                        f"{have[1]} time(s) and will keep reaching them. Nothing new was written.")
            n = con.execute("SELECT count(*) FROM discoveries WHERE role=?", (role,)).fetchone()[0]
            if n >= MAX_NOTES_PER_ROLE:
                return (f"Not written: {role} already holds {n} discoveries, which is past the point of"
                        f" reading them. Prune {DB_PATH.name} - stale lessons cost more than missing ones.")
            cur = con.execute(
                "INSERT INTO discoveries(role, note, situation, tags, issue, wrote_at, sig) "
                "VALUES(?,?,?,?,?,?,?)",
                (role, note[:2000], " ".join(str(situation).split())[:300], clean, issue,
                 datetime.datetime.now().isoformat(timespec="seconds"), _sig(note)))
            return (f"Noted as {role} #{cur.lastrowid}. It will be printed on the report of every "
                    f"{' '.join(clean.split(',')) or role} tool call it matches, newest first"
                    f"{'' if clean else ' (add tags next time and it lands only where it applies)'}.")
    except sqlite3.Error as exc:  # a lesson store that breaks a run is worse than no lesson store
        return f"Not written, and the run carries on: the learnings database said {exc}."


def discoveries_for(role: str, situation: list | None = None, limit: int = SHOW_NOTES) -> str:
    """The block of text a tool prints: what this role already knows about *this* situation.

    Notes whose tags touch the call rank above notes that do not, and within each group the newest
    comes first, because a lesson learned after yours is the one you have not had yet. Returns "" when
    there is nothing to say, so a tool that calls this on every run costs nothing on a clean database.

    THIS is the function that becomes a vector search: same inputs, same block back.
    """
    tokens = {t.lower() for t in (situation or []) if t}
    try:
        with _db() as con:
            rows = con.execute(
                "SELECT id, note, situation, tags, wrote_at, hits FROM discoveries "
                "WHERE role=? ORDER BY wrote_at DESC, id DESC LIMIT 200", (role,)).fetchall()
    except sqlite3.Error:
        return ""
    if not rows:
        return ""
    hits_now, rest = [], []
    for row in rows:
        tags = {t.strip() for t in (row[3] or "").split(",") if t.strip()}
        (hits_now if tags & tokens else rest).append(row)
    chosen = (hits_now + rest)[:limit]
    out = []
    for rid, note, sit, tags, wrote, hits in chosen:
        when = f" ({sit})" if sit else ""
        head = f"[{role} #{rid}"
        head += f", {wrote[:10]}" if wrote else ""
        head += f", seen {hits}x]" if hits else "]"
        out.append(f" - {head} {note[:SHOW_CHARS]}{when}")
    with db_errors():
        with _db() as con:
            con.executemany("UPDATE discoveries SET hits=hits+1 WHERE id=?",
                            [(r[0],) for r in chosen])
    block = "\n".join(out)
    if hits_now:
        return (f"\n\nWHAT EARLIER RUNS LEARNED ABOUT THIS SITUATION ({len(hits_now)} of them, newest"
                f" first - each cost someone renders, none of them are in the skills):\n{block}\n"
                "Take the move they found before spending a render to find it again. If one is wrong "
                "for this panel, note that too - it is how a lesson gets corrected.")
    return (f"\n\nWHAT EARLIER RUNS LEARNED ({len(chosen)}, newest first - nothing here is tagged for "
            f"what you are doing now, so skim it and move on):\n{block}")


def panel_tokens(pinfo: dict) -> list:
    """How a panel describes itself to the lesson store.

    A note tagged for a tight two-handed close-up should reach the next tight two-handed close-up and
    stay off the splash page after it, which needs the call to say what kind of work it is. This is the
    other half of the retrieval seam: tags in, situation out.
    """
    els = [e for e in (pinfo.get("elements") or []) if isinstance(e, dict)]
    styles = [str(e.get("style", "")).strip().lower() for e in els]
    toks = list(styles)
    if any(s in ("speech", "thought", "whisper", "shout") for s in styles):
        toks += ["bubble", "tail"]
    if any(s in ("caption", "narrator") for s in styles):
        toks += ["caption", "narrator"]  # both words are in the tag vocabulary, so a note tagged either lands
    cast = [c for c in (pinfo.get("cast") or []) if c]
    speakers = {str(l.get("speaker", "")).strip() for l in (pinfo.get("lines") or []) if isinstance(l, dict)}
    if len(cast) >= 2 or len([s for s in speakers if s]) >= 2:
        toks.append("two_hander")
    if pinfo.get("face_boxes"):
        toks.append("face")
    if (pinfo.get("lettering_frac") or 0) > 0.33:
        toks.append("tight")
    beat = str(pinfo.get("beat_type", "")).strip().lower()
    if beat in ("dialogue_closeup", "closeup"):
        toks.append("closeup")
    toks.append(beat)
    return [t for t in dict.fromkeys(toks) if t]


def plan_tokens(grid: list, panels: dict, full_bleed: bool) -> list:
    """The same for a page being planned: its rhythm, its beats and how much talk it carries."""
    toks = [f"{len(grid)}x{len(grid[0]) if grid else 0}", "grid"]
    if full_bleed:
        toks.append("splash")
    for p in panels.values():
        beat = str(p.get("beat_type", "")).strip().lower()
        toks.append(beat)
        toks.append("closeup" if beat == "dialogue_closeup" else "")
        toks.append("two_hander" if len([c for c in (p.get("cast") or []) if c]) >= 2 else "")
        toks.append("silent" if not any(str((l.get("text") if isinstance(l, dict) else l) or "").strip()
                                        for l in (p.get("lines") or [])) else "dialogue")
    if len(panels) < 4:
        toks.append("few_panels")
    return [t for t in dict.fromkeys(toks) if t]


def lessons_for_path(path: str) -> str:
    """What the pipeline knows about the kind of picture being looked at, whichever tool is looking.

    `inspect_image` is shared by three roles, so the path decides whose lessons matter: a reference
    sheet or a panel drawing is drawing work, a bubble grid or a page preview is lettering, and a
    wireframe is layout. Without this, an agent would have to remember to ask what its predecessors
    learned, and agents in the middle of a hard panel do not remember to ask.
    """
    p = str(path).replace("\\", "/").lower()
    if "/refs/" in p or p.startswith("refs/"):
        return discoveries_for("illustrator", ["character_sheet", "reference", "model"])
    if "wireframe" in p:
        return discoveries_for("page_layout", ["wireframe", "grid", "pacing"])
    if "_grid" in p:
        # Reading a ruler is the letterer choosing where a balloon goes, so placement lessons belong here.
        return discoveries_for("letterer", ["grid", "coordinates", "placement", "bubble", "tail"])
    if "_preview" in p or p.endswith(".pdf"):
        return discoveries_for("letterer", ["page", "preview", "assembly"])
    if "/pages/" in p or p.startswith("pages/"):
        return discoveries_for("illustrator", ["panel", "raw" if "_raw" in p else "final", "anatomy"])
    return ""


class db_errors:
    """A lesson store must never be the reason a page fails to render."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return exc[0] is sqlite3.Error


@tool
def note_discovery(role: str, note: str, situation: str = "", tags: str = "") -> str:
    """
    Write down something you learned the hard way, so the next agent does not pay for it again.

    Write it when all three are true: it cost you an attempt or more, it will come again on another
    page, and no tool or skill already says it. Say the finding and the move in one or two sentences -
    "on a tight close-up an upward bubble drags its tail down the face midline and the render still
    calls it clean; use `direction: below`, not another tip nudge" - not the story of how you got there.
    Notes are printed automatically on later tool calls that match, so an agent never has to look for
    them. Identical wording is recognised and refused: add to the finding, do not restate it.

    Args:
        role: Which job you were doing when you learned it: page_layout, illustrator, letterer or director.
        note: The finding, then the move that answers it. One or two sentences.
        situation: Where it showed up, briefly - "page 1 panel 3, tight close-up, bubble above".
        tags: Comma list of what it touches, from your skill's vocabulary (e.g. "bubble,direction,face").
    """
    issue = Path(os.environ.get("COMIC_ISSUE_DIR", ".")).name if os.environ.get("COMIC_ISSUE_DIR") else ""
    return record(role, note, situation, tags, issue)


@tool
def show_discoveries(role: str = "", tags: str = "", limit: int = 30) -> str:
    """
    Read what has been written down, newest first: the list behind the blocks agents see on their reports.

    Use it to answer "does this keep happening?" - notes that repeat the same trouble are the pipeline
    asking for a rule or a tool, not another note.

    Args:
        role: One of page_layout, illustrator, letterer, director; empty shows every role's notes.
        tags: Only notes carrying any of these comma-separated tags.
        limit: How many to print.
    """
    want = {t.strip().lower() for t in str(tags).split(",") if t.strip()}
    roles = [role] if role else list(ROLES)
    try:
        with _db() as con:
            rows = con.execute(
                "SELECT role, id, note, situation, tags, wrote_at, hits, issue FROM discoveries "
                "ORDER BY wrote_at DESC, id DESC LIMIT 1000", ()).fetchall()
    except sqlite3.Error as exc:
        return f"Nothing readable in {DB_PATH.name}: {exc}"
    out = []
    for r, rid, note, sit, tg, wrote, hits, issue in rows:
        if r not in roles or (want and not want & {t.strip() for t in (tg or "").split(",")}):
            continue
        out.append(json.dumps({"id": rid, "role": r, "when": wrote[:16], "seen": hits, "tags": tg,
                               "from": issue, "situation": sit, "note": note}, ensure_ascii=False))
        if len(out) >= max(1, int(limit)):
            break
    if not out:
        return f"No discoveries recorded yet{' for ' + role if role else ''}."
    return f"{len(out)} of {DB_PATH.name}, newest first:\n" + "\n".join(out)
