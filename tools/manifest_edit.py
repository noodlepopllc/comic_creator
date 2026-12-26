import json
import os
import re
import tempfile
import time

from smolagents import tool

from . import comic_shapes as shapes

try:  # Windows byte-range locks; on POSIX the caller still gets atomic writes, just no lock
    import msvcrt as _lock_lib
except ImportError:  # pragma: no cover - non-Windows
    try:
        import fcntl as _lock_lib
    except ImportError:
        _lock_lib = None

MAX_INLINE = 2200


class _locked:
    """Serialises read-modify-write on one manifest so two agents cannot clobber each other."""

    def __init__(self, manifest_path: str):
        self.path = str(manifest_path) + ".lock"
        self.handle = None

    def __enter__(self):
        if _lock_lib is None:
            return self
        for _ in range(2000):  # 20 s, then let the caller see the problem
            try:
                self.handle = open(self.path, "a+")
                if hasattr(_lock_lib, "locking"):
                    _lock_lib.locking(self.handle.fileno(), _lock_lib.LK_NBLCK, 1)
                else:
                    _lock_lib.flock(self.handle, _lock_lib.LOCK_EX | _lock_lib.LOCK_NB)
                return self
            except OSError:
                if self.handle:
                    self.handle.close()
                    self.handle = None
                time.sleep(0.01)
        raise TimeoutError(f"{self.path} stayed locked for 20s - another agent never finished")

    def __exit__(self, *exc):
        if self.handle:
            if hasattr(_lock_lib, "locking"):
                _lock_lib.locking(self.handle.fileno(), _lock_lib.LK_UNLCK, 1)
            else:
                _lock_lib.flock(self.handle, _lock_lib.LOCK_UN)
            self.handle.close()
            self.handle = None


def _load(manifest_path: str):
    """Reads the manifest, repairing it if a concurrent write left a torn tail.

    Several agents edit one file, so a half-written document can end up glued to the end of a
    complete one. The first document is the newest whole state: keep it, rewrite atomically, and say
    so instead of failing every later read with "Extra data".
    """
    with open(manifest_path, encoding="utf-8") as f:
        text = f.read()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        try:
            data, end = json.JSONDecoder().raw_decode(text.lstrip())
        except ValueError:
            raise exc
        _save(manifest_path, data)
        print(f"REPAIR: {manifest_path} held {len(text.rstrip()) - end} bytes of torn data after a "
              f"complete document (two agents wrote at once). Kept the document, dropped the tail.")
        return data


def _save(manifest_path: str, data) -> None:
    """Publishes the manifest in one atomic step: a reader sees the old file or the new one, never a
    half-written mixture, and a crash mid-write cannot corrupt the project's memory."""
    directory = os.path.dirname(os.path.abspath(manifest_path)) or "."
    fd, tmp = tempfile.mkstemp(prefix=".manifest-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        # Windows denies the rename for a moment while another process still has the manifest open -
        # one agent reading while another writes - so wait briefly rather than fail the render.
        for attempt in range(40):
            try:
                os.replace(tmp, manifest_path)
                break
            except PermissionError:
                if attempt == 39:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# What the promotion question is actually about: lettering the picture generator drew for the comic -
# balloons, caption boxes, readable words. Marks that belong to the *world* are set dressing: runes on a
# dungeon wall, a mural, a shop sign, a stamped crest. Judging those as lettering is how a run burns its
# entire edit budget painting over furniture while the page stays unfinished, which is what the GPU queue
# looks like when nothing promotes. Distinguishing the two from the wording of the answer is cheap, and
# it errs towards letting the panel through.
SET_DRESSING = ("rune", "glyph", "inscription", "carving", "engraving", "mural", "fresco", "sign",
                "banner", "tattoo", "crest", "sigil", "symbol", "pattern", "texture", "wall", "stone",
                "tapestry", "carved")
DRAWN_LETTERING = ("balloon", "bubble", "caption", "speech", "thought", "words", "letters", "gibberish",
                   "text", "alphabet", "writing", "typography")


def _cast_list(panel: dict) -> list:
    cast = panel.get("cast") or []
    if isinstance(cast, str):
        return [c.strip() for c in cast.split(",") if c.strip()]
    return [c for c in cast if c]


def _cast_audit(panel: dict, where: str) -> str:
    """The sentence that names a wrong number of people, or "" when the panel's own numbers agree.

    A second copy of a character is the model's most reliable failure and the easiest one to catch,
    because both sides of it are already data: `cast` says how many people the panel asked for and
    `face_boxes` says how many heads the drawing has - and a head turned away is still a body in the
    frame, so it counts too. The characters were designed to look nothing like each other, which is what
    makes counting them one of the few counts a vision model gets right.
    """
    cast = _cast_list(panel)
    drawn = len(panel.get("face_boxes") or [])
    if not cast or not drawn or drawn == len(cast) or str(panel.get("extra_figures") or "").strip():
        return ""
    if drawn > len(cast):
        return (f"{where} has {drawn} heads recorded for a cast of {len(cast)}: "
                f"{'someone' if len(cast) != 1 else 'a character'} appears twice. Either a name is "
                "missing from this panel's `cast` - fix the data and redraw, a second take that names "
                "everyone once is cheaper than editing a person out - or the drawing grew a copy of a "
                "figure already in the frame: flag it with qc_flags and redraw. If the extra bodies are "
                "not cast members but a crowd, say so and the count stops asking: "
                f'edit_manifest("{where}.extra_figures", "two guards at the door").')
    return (f"{where} lists {len(cast)} characters and was recorded with {drawn} head"
            f"{'' if drawn == 1 else 's'} - lettering will set a bubble over the one that is not there. "
            f'Record every head with edit_manifest("{where}.face_boxes.-", "34, 8, 62, 42"), or take '
            "the name nobody drew out of `cast`.")


def promotion_gate(dst_path: str, manifest_path: str = "comic_manifest.json") -> str:
    """Refuse a panel promotion whose art never answered the drawn-in-lettering question, else "".

    Nothing downstream can see the difference between clean art and art the generator lettered itself: a
    drawn-in balloon reads as free air to the lettering solver, so vector bubbles land on top of ghost
    balloons and the page ships with two of them. Only whoever looks at the raw picture can tell, so the
    answer is made a condition of calling the art finished - and it is recorded on the panel, where
    anyone can read it afterwards.

    The refusal has to be readable as one instruction. It is returned in the middle of a tool call that
    is about to be retried verbatim, so a paragraph of background is a paragraph the agent will not act
    on: say what is missing, name the exact call that closes it, and say it in two sentences.
    """
    m = re.search(r"page_(\d+)_panel_(\d+)_final\.jpg$", dst_path.replace("\\", "/"))
    if not m or not os.path.exists(manifest_path):
        return ""
    man = _load(manifest_path)
    pinfo = (man.get("pages", {}).get(str(int(m.group(1))), {}).get("panels", {})
             .get(str(int(m.group(2)))))
    if not isinstance(pinfo, dict):
        return ""
    where = f"pages.{int(m.group(1))}.panels.{int(m.group(2))}"
    answer = str(pinfo.get("baked_text", "")).strip()
    if not answer:
        return (f'BLOCKED - answer the drawn-in-lettering question first: run '
                f'edit_manifest("{where}.baked_text", "clean") if the picture holds no speech balloon, '
                'caption box or readable word, then call copy_workspace_file again. Marks that belong to '
                'the setting (runes on a wall, a mural, a sign) are set dressing, not lettering: answer '
                '"clean" and spend no edit pass on them.')
    if answer.lower() in ("clean", "none", "no", "no text", "no lettering"):
        return _cast_audit(pinfo, where)
    low = answer.lower()
    if any(w in low for w in SET_DRESSING) and not any(w in low for w in DRAWN_LETTERING):
        # set dressing: the panel is promotable and no edit pass is owed for it
        return _cast_audit(pinfo, where)
    return (f'BLOCKED - this panel reports "{answer}", and lettering drawn into the art is the one thing '
            'the vector lettering cannot work around: its own bubbles land on top of it. Spend one edit '
            'pass on "remove all text, letters and speech balloon shapes, keep the figures, poses, '
            f'lighting and background identical", then edit_manifest("{where}.baked_text", "clean"), '
            "then promote. If those marks are part of the room rather than a balloon (runes, a mural, a "
            'sign), answer "clean" instead - do not paint over furniture.')


def _parts(path: str):
    return [p for p in path.replace("/", ".").split(".") if p]


def _shape(node) -> str:
    if isinstance(node, dict):
        keys = ", ".join(list(node)[:14])
        return f"dict({len(node)} keys: {keys})"
    if isinstance(node, list):
        return f"list({len(node)} items)"
    return json.dumps(node)


def _brief(node) -> str:
    """Compact JSON when small, otherwise a map of where to look next."""
    text = json.dumps(node)
    if len(text) <= MAX_INLINE:
        return text
    if isinstance(node, (dict, list)):
        items = node.items() if isinstance(node, dict) else enumerate(node)
        lines = [f"  {_shape(v)}  <- {k}" for k, v in items]
        return "Too large to inline. Read a child path:\n" + "\n".join(lines) + f"\n(root is {json.dumps(node, separators=(',', ':'))[:60]}...)"
    return text[:MAX_INLINE] + "..."


def _parse_value(value: str):
    """JSON if valid, 'a, b, c' of numbers as a list, else the raw string."""
    text = value.strip()
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        pass
    try:
        # Bubble text needs line breaks, and a model often sends a real newline instead of \\n.
        return json.loads(text, strict=False)
    except (ValueError, TypeError):
        pass
    chunks = [c.strip() for c in text.split(",")]
    if len(chunks) > 1 and all(c.lstrip("-").replace(".", "", 1).isdigit() for c in chunks):
        return [float(c) for c in chunks]
    return value


def _page_hint(path: str) -> str:
    parts = _parts(path)
    if len(parts) > 1 and parts[0] == "pages":
        return f" Re-run render_comic_page({parts[1]})."
    return ""


@tool
def show_manifest(path: str = "", manifest_path: str = "comic_manifest.json") -> str:
    """
    Reads one slice of comic_manifest.json so you never re-read or re-write the whole file.
    Call with no path to see the shape of the manifest, then drill into the child you need.

    Args:
        path: Dot path into the manifest, e.g. "", "pages", "pages.1.panels.3",
            "pages.1.panels.3.elements.0". List entries are indexed by position.
        manifest_path: Path to comic_manifest.json.
    """
    try:
        data = _load(manifest_path)
    except FileNotFoundError:
        return f"Error: {manifest_path} not found. Create it once with write_workspace_file."
    except json.JSONDecodeError as exc:
        return f"Error: {manifest_path} is not valid JSON: {exc}"

    node = data
    for i, part in enumerate(_parts(path)):
        if isinstance(node, list):
            if not part.lstrip("-").isdigit():
                return f"Error: '{part}' is not a list index in '{path}'."
            try:
                node = node[int(part)]
            except IndexError:
                return f"Error: index {part} out of range at '{'.'.join(_parts(path)[:i])}' ({len(node)} items)."
        elif isinstance(node, dict):
            if part not in node:
                return f"Error: no key '{part}' at '{'.'.join(_parts(path)[:i])}'. Children: {_shape(node)}"
            node = node[part]
        else:
            return f"Error: '{part}' in '{path}' is a value ({json.dumps(node)}), it has no children."
    text = _brief(node)
    # What the data contradicts about itself. A line written for a character who never made the panel's
    # `cast`, and a `dialogue_load` the words have outgrown, are both true one edit at a time and never
    # visible at the moment they become true - so they are said where a page actually gets looked at.
    gaps = []
    if isinstance(node, dict) and isinstance(node.get("panels"), dict):
        for pid, panel in node["panels"].items():
            if isinstance(panel, dict):
                gaps += _panel_gaps(panel, f"{path}.panels.{pid}")
    elif isinstance(node, dict) and str(path).strip(".") in ("", "pages"):
        for pn, page in (node.get("pages", {}) if str(path).strip(".") == "" else node).items():
            for pid, panel in (page.get("panels") or {}).items() if isinstance(page, dict) else ():
                if isinstance(panel, dict):
                    gaps += _panel_gaps(panel, f"pages.{pn}.panels.{pid}")
    if gaps:
        text += "\n\nWorth knowing: " + "; ".join(gaps[:6]) + "."
    return text


def _panel_gaps(panel: dict, where: str) -> list:
    """The two things a panel's own words can contradict, in sentences that name the fix.

    `cast` is who the illustrator draws a reference sheet for, so a speaker left out of it is a named
    voice given to an unnamed body. `dialogue_load` is the label the grid was chosen with, so a panel
    labelled `none` that has acquired a line - or `heavy` that lost them all - was planned for paper it
    is not getting. One implementation for both moments they surface: when a line is written, and when a
    page is reviewed.
    """
    cast = _cast_list(panel)
    lines = panel.get("lines") or []
    if not isinstance(lines, list):
        return []
    speakers = [str(l.get("speaker", "")).strip() for l in lines if isinstance(l, dict)]
    # A caption is furniture, not a bubble: `plan_comic_page` sizes a panel by the balloons it has to
    # hold, so a panel carrying only a caption really is a `none` panel and must not be nagged about it.
    said = [ln for ln in lines if str((ln.get("text") if isinstance(ln, dict) else ln) or "").strip()
            and (not isinstance(ln, dict)
                 or str(ln.get("kind", "speech")).strip().lower() in shapes.DIALOGUE_STYLES)]
    captions = len(lines) - len(said)
    load = str(panel.get("dialogue_load", "")).strip().lower()
    missing = [s for s in dict.fromkeys(speakers) if s and s not in cast]
    gaps = ([f"{', '.join(missing)} speak{'s' if len(missing) == 1 else ''} in `{where}` and "
             f"{'is' if len(missing) == 1 else 'are'} not in its `cast` - reference sheets are drawn for "
             f"`cast` alone, so whoever says{' it' if len(missing) == 1 else ' these lines'} would be "
             "drawn as a stranger to the book. Fix:"
             f' edit_manifest("{where}.cast", "... , {", ".join(missing)}")'] if missing else [])
    audit = _cast_audit(panel, f"`{where}`")
    if audit:
        gaps.append(audit)
    if (load == "none") != (len(said) == 0):
        gaps.append(f"`{where}` is labelled `dialogue_load: {load or '(unset)'}` and holds {len(said)} "
                    "bubble" + ("" if len(said) == 1 else "s")
                    + (f" plus {captions} caption{'' if captions == 1 else 's'}, which is furniture and "
                       "changes no label" if captions else "")
                    + ". The label is what the panel's size was chosen for, so match one to the other: "
                      "write `none` if the picture is meant to carry this panel alone, or give the panel "
                      "the paper its lines need.")
    return gaps


def _lines_audit(path: str, manifest_path: str) -> str:
    """Measure a panel's dialogue the moment it is written, and put the numbers back on the panel.

    A page is usually planned before anyone has written a word of it, so `plan_comic_page` measures every
    panel at zero words and every size-versus-words rule passes on empty data. The lines arrive afterwards
    through this tool, and this is the last moment they are free to change: after the art exists, the same
    sentence costs a redraw. The panel's `words`/`speakers`/`word_budget` are rewritten here for the same
    reason - a planned-zero left sitting in the manifest is what makes a page look measured when it never
    was.
    """
    p = _parts(path)
    if len(p) < 5 or p[0] != "pages" or p[2] != "panels" or p[4] != "lines":
        return ""
    try:
        man = _load(manifest_path)
        panel = man["pages"][p[1]]["panels"][p[3]]
    except (KeyError, IndexError, TypeError, FileNotFoundError, json.JSONDecodeError):
        return ""
    lines, rect = panel.get("lines") or [], panel.get("pdf_rect")
    if not isinstance(lines, list) or not isinstance(rect, list):
        return ""   # a panel with no printed size yet has nothing to be measured against
    try:  # late import: plan_comic_page imports from this module
        from tools.plan_comic_page import panel_word_report
    except ImportError:  # run as a bare module next to its own tools
        from plan_comic_page import panel_word_report
    nums, rejects, overs, notes = panel_word_report(rect, lines, p[3])
    panel.update(nums)
    # Two numbers the words themselves contradict. `cast` is who the illustrator draws a reference sheet
    # for, so a speaker left out of it arrives as an unnamed extra saying a named character's line - and
    # lines are usually written here, long after the plan built `cast` from whatever existed then.
    # `dialogue_load` is the other one: it is the label the grid was chosen with, and it stops being true
    # the moment the words land in a different panel than the plan imagined.
    gaps = _panel_gaps(panel, f"pages.{p[1]}.panels.{p[3]}")
    with _locked(manifest_path):
        _save(manifest_path, man)
    found = "; ".join(rejects + overs + notes)
    says = ([f"\nThose lines measured against the panel's printed size: {found}. The words are free"
             " right now and expensive later - cut or split a line here, or ask page_layout for a bigger"
             " frame, rather than rendering the art and finding out afterwards."] if found else [])
    if gaps:
        says.append(f"\nWorth knowing: {'; '.join(gaps)}.")
    return "".join(says)


@tool
def edit_manifest(
    path: str,
    value: str = "",
    delete: bool = False,
    manifest_path: str = "comic_manifest.json",
) -> str:
    """
    Changes ONE value in comic_manifest.json so a single panel, bubble or coordinate can be revised
    without re-sending the whole manifest. Reports the old and new value; then re-render to look at it.

    Path syntax is dot separated, list entries by index, and ".-" appends to a list:
      edit_manifest("pages.1.panels.2.story_beat", "<what this panel shows, who is in it, what it sells>")
      edit_manifest("pages.1.panels.2.dialogue_load", "heavy")
      edit_manifest("pages.1.page_goal", "<the turn this page turns, from story.md>")
      edit_manifest("pages.1.panels.2.elements.-", '{"style":"speech","text":"<the line, in the speaker\'s words>","rect_pct":[50,2,96,20],"tail_tip_pct":[48,40],"font_size":8.5}')
      edit_manifest("pages.1.panels.2.elements.0.rect_pct", "46, 2, 98, 26")
      edit_manifest("pages.1.panels.2.elements.1", delete=True)

    Args:
        path: Dot path of the node to change, e.g. "pages.1.panels.2.elements.0.rect_pct".
        value: New value as JSON. Bare "50, 1, 98, 24" becomes a number list, anything that is not
            JSON is stored as a string. Ignored when delete=True.
        delete: Remove that key or list entry instead of setting it.
        manifest_path: Path to comic_manifest.json.
    """
    parts = _parts(path)
    if not parts:
        return "Error: path is empty. Use a path like 'pages.1.panels.2.story_beat'."
    if delete and len(parts) < 2:
        return "Error: refusing to delete the whole manifest."

    try:
        data = _load(manifest_path)
    except FileNotFoundError:
        return f"Error: {manifest_path} not found. Create it once with write_workspace_file."
    except json.JSONDecodeError as exc:
        return f"Error: {manifest_path} is not valid JSON: {exc}"

    node = data
    for i, part in enumerate(parts[:-1]):
        if isinstance(node, list):
            if not part.lstrip("-").isdigit():
                return f"Error: '{part}' is not a list index in '{path}'."
            try:
                node = node[int(part)]
            except IndexError:
                return f"Error: index {part} out of range at '{'.'.join(parts[:i])}' ({len(node)} items)."
        elif isinstance(node, dict):
            if part not in node:
                return (
                    f"Error: no '{part}' at '{'.'.join(parts[:i])}'. Children: {_shape(node)}. "
                    "Plan that page with plan_comic_page, or edit a path that exists."
                )
            node = node[part]
        else:
            return f"Error: '{part}' in '{path}' is a value ({json.dumps(node)}), it has no children."

    last = parts[-1]
    parent_kind = "list" if isinstance(node, list) else "dict"
    new_val = None if delete else _parse_value(value)
    if isinstance(new_val, str) and new_val[:1] in "{[":
        return f"Error: that value looks like JSON but does not parse. Fix it and resend: {new_val[:160]}"

    if last in ("-", "append"):
        if parent_kind != "list":
            return f"Error: '{'.'.join(parts[:-1])}' is not a list, so it cannot be appended to."
        if delete:
            if not node:
                return "Error: list is empty, nothing to delete."
            old = node.pop()
        else:
            node.append(new_val)
            old = None
        with _locked(manifest_path):
            _save(manifest_path, data)
        where = ".".join(parts[:-1])
        return (f"{where}[{len(node) - 1 if not delete else 'last'}]: {_shape(old)} -> "
                f"{_shape(new_val) if not delete else 'deleted'}.{_page_hint(path)}"
                + ("" if delete else _lines_audit(path, manifest_path)))

    if parent_kind == "list":
        if not last.lstrip("-").isdigit():
            return f"Error: '{last}' is not a list index in '{path}'."
        idx = int(last)
        if idx >= len(node) or idx < -len(node):
            return f"Error: index {last} out of range ({len(node)} items). Append with '{'.'.join(parts[:-1])}.-'."
        old = node[idx]
        if delete:
            del node[idx]
        else:
            node[idx] = new_val
    else:
        if last not in node:
            if delete:
                return f"Error: no key '{last}' here. Children: {_shape(node)}"
            if not isinstance(new_val, (dict, list)) and not str(new_val).strip():
                return f"Error: key '{last}' does not exist and value is empty. Pass the JSON you want to create."
        old = node.get(last)
        if delete:
            node.pop(last, None)
        else:
            node[last] = new_val

    with _locked(manifest_path):
        _save(manifest_path, data)
    return (f"{'.'.join(parts)}: {json.dumps(old)} -> "
            f"{json.dumps(new_val) if not delete else 'deleted'}.{_page_hint(path)}"
            + ("" if delete else _lines_audit(path, manifest_path)))
