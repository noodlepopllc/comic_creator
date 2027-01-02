"""One page's worth of context, so a director does not carry the whole issue in its head.

The manifest was always meant to be the memory, but until now the director ran the whole book in one
conversation: every tool report it ever saw stayed in that context and went out again on every step, so
page 8 costs more than page 1 and page 20 costs more than the model can think with. This module is the
other half of running one page per conversation: given nothing but the manifest, it says where the issue
stands and what happened last page, in a few hundred characters, and that is the entire briefing a fresh
run needs.

Everything here is derived from data that is already in `comic_manifest.json`, so it cannot go stale in
the way a running summary does - re-run it and it tells the truth about the current files. A director who
wants to add something the fields cannot hold writes `pages.N.recap` outright, and that text wins: the
data is the default, not the ceiling.
"""
import json
import os
import re

from smolagents import tool

MAX_LINE = 96          # one panel's beat, as it reads in a briefing
MAX_RECAP = 1500       # the whole recap: longer and it is a page of its own, not a summary

_ART = re.compile(r"page_(\d+)_panel_(\d+)_final\.(?:png|jpg)$")


def _panels(manifest: dict, page_num) -> dict:
    return (manifest.get("pages", {}).get(str(int(page_num)), {}) or {}).get("panels", {}) or {}


def _names(manifest: dict) -> dict:
    """id -> the name the book uses, because a briefing that says char_02_quin reads like a log line."""
    chars = manifest.get("characters") or {}
    items = chars.values() if isinstance(chars, dict) else chars
    out = {}
    for key, c in (chars.items() if isinstance(chars, dict) else [(x.get("id"), x) for x in items]):
        if isinstance(c, dict):
            # Keyed lower case: a manifest may call its cast CHAR_ALORA while a panel says char_alora,
            # and a briefing that prints ids reads like a log file instead of a comic.
            ident = str(c.get("id") or key)
            out[ident.lower()] = str(c.get("name") or ident)
    return out


def _said(panel: dict) -> str:
    """What the panel's last words are, which is what a page-turn actually turns on."""
    for ln in reversed(panel.get("lines") or []):
        txt = str(ln.get("text") if isinstance(ln, dict) else ln).strip()
        if txt:
            return txt
    return ""


def _panel_lines(manifest: dict, panel_id, panel: dict) -> str:
    who = _names(manifest)
    cast = panel.get("cast") or []
    if isinstance(cast, str):
        cast = [c.strip() for c in cast.split(",") if c.strip()]
    cast = [who.get(str(c).lower(), str(c)) for c in cast]
    art = "art" if art_done(panel) else "no art"
    words = "words" if _said(panel) else "wordless"
    head = f"  {panel_id}: [{' + '.join(cast) if cast else 'nobody'}, {art}, {words}]"
    story = " ".join(str(panel.get("story_beat") or "").split())
    last = _said(panel)
    if last:
        story = (story + ' - ends "' + last + '"') if story else 'ends "' + last + '"'
    room = MAX_LINE - len(head)
    if len(story) > room:
        story = story[:max(0, room - 3)].rstrip() + "..."
    return f"{head} {story}"


def art_done(panel: dict) -> bool:
    """Whether this panel's drawing exists as a file.

    A panel PDF counts because only artwork can have produced it: a run that was interrupted after
    assembling still has its art, and a brief that called that panel empty would send the next
    conversation to draw it a second time.
    """
    return (_exists(str(panel.get("final_image") or ""))
            or _exists(str(panel.get("panel_pdf") or "")))


def _exists(path: str) -> bool:
    return bool(path) and os.path.exists(path)


def page_status(manifest: dict, page_num) -> str:
    """One line saying how far this page has actually got - files, not intentions."""
    page = manifest.get("pages", {}).get(str(int(page_num))) or {}
    panels = page.get("panels") or {}
    if not panels:
        return f"page {page_num}: not planned"
    n = len(panels)
    order = sorted(panels, key=lambda k: int(k))
    art = sum(1 for k in order if art_done(panels[k]))
    pdf = _exists(f"pages/page_{int(page_num):02d}.pdf")
    debt = [f"{k}: {' '.join(sorted({str(f).split(' - ')[0][:24] for f in (panels[k].get('qc_flags') or [])}))}"
            for k in order if panels[k].get("qc_flags")]
    debt += [f"{k}: redraw" for k in order if panels[k].get("redraw")]
    debt += [f"{k}: split" for k in order if panels[k].get("split")]
    return (f"page {page_num}: {n} panels, art {art}/{n}, "
            f"{'page.pdf' if pdf else 'page not assembled'}"
            + (", DEBTS " + "; ".join(debt) if debt else ""))


def issue_status(manifest: dict) -> str:
    """The whole book in one line per page - where a run that just started can find itself."""
    pages = manifest.get("pages") or {}
    lines = [page_status(manifest, p) for p in sorted(pages, key=lambda k: (int(k) != 0, int(k)))]
    return (f"TITLE {manifest.get('title', '?')}"
            + (f" | {len(pages)} pages in the manifest" if pages else " | nothing planned yet") + "\n"
            + "\n".join(lines))


def page_recap(manifest: dict, page_num) -> str:
    """What happened on a page, in the order a reader met it. Written text wins over derived text."""
    page = manifest.get("pages", {}).get(str(int(page_num))) or {}
    if not page:
        return ""
    written = " ".join(str(page.get("recap") or "").split())
    if written:
        return f"PAGE {page_num} RECAP (written by a director):\n{written[:MAX_RECAP]}"
    panels = page.get("panels") or {}
    order = sorted(panels, key=lambda k: int(k))
    pnum = str(int(page_num))
    body = [f"PAGE {page_num} RECAP - goal: {str(page.get('page_goal') or '(none written)').strip()}"]
    body += [_panel_lines(manifest, k, panels[k]) for k in order]
    debt = [f"{k}: " + ", ".join(str(f) for f in (panels[k].get("qc_flags") or []))
            for k in order if panels[k].get("qc_flags")]
    if debt:
        body.append("  still owed: " + "; ".join(debt))
    text = "\n".join(body)
    if len(text) > MAX_RECAP:      # a 9-panel page still has to fit in a briefing
        keep = "\n".join(body[:2])
        text = keep + f"\n  ... {len(order) - 1} more panels - show_manifest('{pnum}.panels') for the rest"
    return text


def parse_pages(arg: str) -> list:
    """`12-20` or `12` from the command line, or [] for "the whole book"."""
    m = re.fullmatch(r"\s*(\d+)\s*(?:-|to)\s*(\d+)\s*", str(arg or ""))
    if m:
        return list(range(int(m.group(1)), int(m.group(2)) + 1))
    return [int(arg)] if str(arg).strip().isdigit() else []


def page_complete(manifest: dict, page_num) -> bool:
    """Everything this page can hold is already on disk.

    A panel counts as finished when its art is on disk - the picture carries its own lettering now, so
    there is no separate lettering pass to wait for. This is what lets a restarted run resume instead of
    doing finished work over again: with no page named on the command line, finished pages are skipped.

    A panel marked for a redraw or a split is never finished: that is work someone still owes it.

    A qc_flag left on promoted art is different, and the house rule already says so - one edit pass is
    spent on it, and if the mistake survives the panel is promoted anyway and the flag stays as a debt.
    `page_status` prints those under DEBTS and `merge_comic_pdf` repeats them at the end, so the book
    carries its known flaws in the open. Counting a settled debt as unfinished work is what made a
    driver re-run a page that could not change, give up after the second attempt, and leave the rest of
    the issue undrawn. A flag on art that never landed is still unfinished - `art_done` says so.
    """
    panels = _panels(manifest, page_num)
    if not panels:
        return False
    if not all(art_done(p) for p in panels.values()):
        return False
    if any(p.get("redraw") or p.get("split") for p in panels.values()):
        return False
    return _exists(f"pages/page_{int(page_num):02d}.pdf")


def page_order(manifest: dict, requested: list | None = None) -> list:
    """Which conversations to run, in the order to run them - one entry per conversation.

    The cover goes last, because by then the interior has settled what the characters and the room look
    like, and a cover drawn first is a cover that gets redrawn.
    """
    planned = {int(p) for p in (manifest.get("pages") or {})}
    total = int(manifest.get("page_count") or 0) or (max(planned) if planned else 0)
    if requested:
        return list(requested)
    pages = sorted({*planned, *range(1, total + 1)} - {0})
    if not planned or not os.path.exists("pages/page_00.pdf"):
        pages.append(0)
    return pages


def compose_brief(manifest: dict, page_num, total: int | None = None) -> str:
    """Everything a fresh conversation needs to work one page and only one page."""
    if total is None:   # the book's length is in the file, not in whoever started this conversation
        planned = [int(p) for p in (manifest.get("pages") or {})]
        total = int(manifest.get("page_count") or 0) or (max(planned) if planned else 0) or None
    here = page_status(manifest, page_num)
    out = [f"PAGE {page_num}" + (f" of {total}" if total else "") + f" - {here}"]
    line = str((manifest.get("page_map") or {}).get(str(int(page_num)))
               or (manifest.get("page_map") or {}).get(int(page_num)) or "").strip()
    if line:
        out.append(f"FROM THE PAGE MAP: {line}")
    elif manifest.get("page_map"):
        out.append(f"FROM THE PAGE MAP: page {page_num} has no line in `page_map` - ask what it is for "
                   "before planning it, and write the line.")
    else:
        out.append(f"FROM THE PAGE MAP: this issue has no `page_map`, so nothing says what page "
                   f"{page_num} is for. Write one - a line per page - before planning more.")
    prev = int(page_num) - 1
    if prev >= 0 and (manifest.get("pages") or {}).get(str(prev)):
        out.append(page_recap(manifest, prev))
    out.append("Work this page only. The manifest is the record: read what you need with show_manifest, "
               "and do not ask what happened before - it is above, or in the file.")
    return "\n".join(out)


@tool
def page_brief(page_num: int, manifest_path: str = "comic_manifest.json") -> str:
    """
    Everything one page needs and nothing the rest of the issue would cost: this page's real state, the
    previous page's recap, and where the book stands.

    A page is worked in its own conversation, which is what keeps an issue of any length affordable - so
    instead of remembering, ask. The answer is derived from `comic_manifest.json` and the files on disk,
    so it cannot drift from the truth the way a running summary does.

    Args:
        page_num: The page you are working, 0 for the cover.
        manifest_path: Project manifest to read.
    """
    try:
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError) as exc:
        return f"Error: cannot read {manifest_path} for a brief: {exc}"
    total = len(manifest.get("pages") or {}) or None
    return compose_brief(manifest, int(page_num), total) + "\n\nTHE BOOK\n" + issue_status(manifest)
