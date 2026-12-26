import json
import os
import re
import textwrap
import cv2
import numpy as np
import fitz
from smolagents import tool

from . import comic_shapes as shapes
from .discoveries import discoveries_for, plan_tokens
from .manifest_edit import _load, _save

# Standard US Comic Trim in PDF points (1 pt = 1/72 inch)
PAGE_W = 477.0
PAGE_H = 738.0
MARGIN = 24.0
GUTTER = 12.0
# Pixels are bought by the inch, not by a fixed long side. A 960 px frame was 330 ppi on a third-page
# panel and 155 ppi on a full-width one: half the book printed soft while the other half paid twice for
# ... detail no printer can show. So the canvas now comes from the size the panel PRINTS at. Klein 4B
# is trained at 2K and documents 2560 px on the longest side (2560x2560 square included), so PRINT_PPI
# is the one number that trades sharpness for GPU time and 2560 px is the ceiling it can never pass.
PRINT_PPI = 220.0
MAX_PX = 2560        # documented longest side (aspects_resolutions.txt); 2K is what it was trained at
MIN_LONG = 896       # never send the model a postage stamp: below this, buy extra pixels anyway
BLEED = 1.2          # panels are drawn 20% larger than their frame so a trim only ever cuts bleed
# The panel size comic_rules.txt's 50-75 words assumes: a quarter of a 6.63x10.25 in trim. A panel
# smaller than that cannot hold the same type at a readable size, so its word budget shrinks with its
# printed area. Measured here, before the art, because the same copy in a third-page panel is the same
# `dialogue_need` fraction as in a splash - area says nothing about how big the type has to be.
REF_PANEL_IN2 = 15.0
# A page's trim is 6.63x10.25 in, so a 3x2 grid gives roughly 15 in² a panel and a 4x2 grid roughly
# 7.5. Which is to say the grid decides what a panel can hold before a word of it is written: two people
# talking want a landscape quarter-page, and a panel the size of a postage stamp is one line, a reaction
# or an insert. The numbers below are the two sizes where the shape stops matching the words - a normal
# third-of-a-page panel (8.9 in²) is not "small", and saying so on every page would be noise.
TWO_PERSON_IN2 = 9.0
SMALL_PANEL_IN2 = 6.0
# comic_rules.txt §1: 4 to 6 panels on a standard page, and vary panel shapes for pacing. Nothing here
# used to look at either, and a page of full-width panels never fails a measurable rule, so an issue
# drifts to three identical band pages and reads in one rhythm. Both numbers are said, not enforced:
# a splash, a montage or a deliberate motif is allowed to break them on purpose.
PANELS_MIN, PANELS_MAX = 4, 8

VALID_BEAT_TYPES = {
    "establishing",
    "dialogue_closeup",
    "slapstick_wide",
    "vertical_reveal",
    "climax_splash",
    "cover_splash",
    "action_beat",
}

def _snap(val: float, step: int = 16) -> int:
    return max(step, int(round(val / step) * step))


def grid_shape(grid_matrix: list) -> str:
    """A page's shape with the panel numbers taken off it, so two pages can be compared as shapes.

    Which panel is called 1 and which 5 says nothing about how a page is laid out: `[[1, 1], [2, 2]]`
    and `[[7, 7], [8, 8]]` are the same page. Panels are renumbered in the order they appear reading
    down the page, and the rows are joined so the string can be quoted back to the planner as the
    rhythm it describes - `1, 1 | 2, 2 | 3, 3` is three stacked bands, whoever numbered them.
    """
    seen: dict = {}
    return " | ".join(",".join(str(seen.setdefault(pid, len(seen) + 1)) for pid in row)
                      for row in grid_matrix or [])


def _long_px(box_w: float, box_h: float, ppi: float = PRINT_PPI) -> int:
    """How many pixels the long side of this panel's drawing is worth, given how big it prints."""
    inches = max(box_w, box_h) / 72.0
    return int(max(MIN_LONG, min(MAX_PX, inches * ppi)))


def _authored_lines(lines) -> list | None:
    """A plan's `lines` in the shape the panel stores them in, or None when the plan said nothing.

    Writing the dialogue into the plan instead of after it is what lets the plan answer "does this page
    fit" while the answer is still free: the words can be measured against the space before anyone has
    drawn a single frame.
    """
    if lines is None:
        return None
    if isinstance(lines, str):
        lines = [l for l in re.split(r"[\r\n]+|;", lines) if l.strip()]
    out = []
    for ln in lines or []:
        if isinstance(ln, dict):
            out.append({"speaker": str(ln.get("speaker", "")),
                        "kind": str(ln.get("kind", "speech")),
                        "text": str(ln.get("text", ""))})
        elif isinstance(ln, str) and ln.strip():
            who, _, what = ln.partition(":")
            if " " in who.strip() or len(what) < 2:  # no "SPEAKER: " prefix to be had
                who, what = "", ln
            out.append({"speaker": who.strip(), "kind": "speech", "text": what.strip()})
    return out


def _canvas(box_w: float, box_h: float, long_side: int, cap: int = MAX_PX) -> tuple:
    """The /16-aligned canvas that keeps this panel's own aspect ratio as closely as possible.

    FLUX only requires multiples of 16, so the sizes must never be rounded to a coarse step or
    clamped by a minimum that applies to both axes: a wide strip planned as 429x128 pts needs
    roughly 1280x384, and flooring its short side at 512 silently asked for a 1.8:1 drawing to
    fill a 3.34:1 frame - which is how 46% of the artwork, and a character's chin, got cut away.
    A ratio the renderer can match within 2% is a panel that is never cropped at all.
    """
    ratio = box_w / box_h
    target = int(max(64, min(cap, long_side)))
    best = None
    for long_px in range(max(64, target - 80), min(cap, target + 160) + 1, 16):
        w, h = (long_px, long_px / ratio) if box_w >= box_h else (long_px * ratio, long_px)
        w, h = _snap(w), _snap(h)
        err = abs((w / h) / ratio - 1.0)
        if best is None or err < best[0]:
            best = (err, w, h)
    return best[1], best[2]

def panel_word_report(pdf_rect, lines: list, label: str = "") -> tuple:
    """Measure one panel's dialogue against the paper it prints on.

    The same arithmetic for both moments the words exist: inside `plan_comic_page`, and afterwards when
    `edit_manifest` writes `lines` into a panel that was already planned. The second one is why this is a
    function at all - a page planned before anyone wrote its dialogue measures every panel at zero words,
    so on a real run the size-versus-words rules never fire once. One implementation, two callers, so the
    sentence reads the same whichever moment it came from.

    Returns (numbers, rejects, overs, notes): what to keep on the panel, what makes this layout
    unworkable, what this panel cannot hold, and what is worth knowing. `label` only names the panel
    inside the sentences; everything else here is the arithmetic comic_rules.txt §4 describes in prose.
    """
    x0, y0, x1, y1 = pdf_rect
    bounds = fitz.Rect(x0, y0, x1, y1)
    in2 = (x1 - x0) * (y1 - y0) / 5184.0
    dims = f"{(x1 - x0) / 72:.2f}x{(y1 - y0) / 72:.2f} in ({round(in2)} in²)"
    who = f"panel {label} " if label else "this panel "
    font_path = shapes.HOUSE_FONT  # measured in the face the page will actually be lettered in
    est_font = shapes.get_font(font_path if os.path.exists(font_path) else None)
    need = 0.0
    for ln in lines:
        kind = str(ln.get("kind", "speech")) if isinstance(ln, dict) else "speech"
        if kind not in shapes.DIALOGUE_STYLES:
            continue
        need += shapes.lettering_frac(
            str(ln.get("text", "")) if isinstance(ln, dict) else str(ln), bounds, style=kind,
            font=est_font, font_name="comic" if est_font else "helv",
            inner=shapes.TEXT_INSET.get(kind, (0.12, 0.12)),
            puff=shapes.THOUGHT_PUFF if kind == "thought" else 0.0)
    said = [str(ln.get("text", "")) if isinstance(ln, dict) else str(ln) for ln in lines]
    words = sum(shapes.word_count(t) for t in said)
    longest = max((shapes.word_count(t) for t in said), default=0)
    heard = {str(ln.get("speaker")) for ln in lines if isinstance(ln, dict) and ln.get("speaker")}
    said_n = sum(1 for ln in lines if isinstance(ln, dict)
                 and str(ln.get("kind", "speech")) in shapes.DIALOGUE_STYLES)
    # The flat 50-75 from comic_rules.txt §4 is a ceiling for a full-size panel, not an allowance for
    # every panel: what a panel can carry goes with the room it prints in.
    budget = min(shapes.WORDS_PANEL[1], shapes.WORDS_PANEL[1] * in2 / REF_PANEL_IN2)
    nums = {"dialogue_need": round(need, 3), "words": words, "word_budget": round(budget),
            "speakers": len(heard)}
    rejects, overs, notes = [], [], []
    if words > budget:
        overs.append(f"{who}carries {words} words in a {dims} panel, which holds about {round(budget)} "
                     "(comic_rules.txt §4's 50-75 is what a full-size panel holds, and a smaller one "
                     "holds proportionally less)")
    elif words > shapes.WORDS_PANEL[0]:
        notes.append(f"{who}carries {words} words")
    if longest > shapes.WORDS_BUBBLE[1]:
        notes.append(f"{who}has a {longest}-word bubble, above the 25-35 the rules allow: split it into "
                     "linked bubbles, one idea each")
    # What a panel is good FOR comes from how much paper it is. A two-person exchange wants a landscape
    # quarter-page: two heads that both read, and two bubbles that can sit in the right order. A panel
    # half that size is a reaction, an insert, one line, or a sound effect.
    if len(heard) >= 2 and said_n >= 3 and in2 < SMALL_PANEL_IN2:
        rejects.append(f"{who}has {len(heard)} speakers and {said_n} bubbles in a {dims} panel. There is "
                       f"no arrangement of {said_n} bubbles in {round(in2)} in² that reads in order: span"
                       " it across another column, or give each speaker their own panel")
    elif len(heard) >= 2 and in2 < TWO_PERSON_IN2:
        notes.append(f"{who}is a two-person exchange in a {dims} panel, where an exchange wants about "
                     f"{TWO_PERSON_IN2:.0f} in² for both bubbles to read in order")
    elif said_n >= 3 and in2 < SMALL_PANEL_IN2:
        notes.append(f"{who}has {said_n} bubbles in a {dims} panel, which is a size for one line, a "
                     "reaction, an insert or a sound effect")
    if need > shapes.PANEL_LETTERING_FRAC:
        overs.append(f"{who}has words that want {round(need * 100)}% of the panel")
    elif need > shapes.LETTERING_WARN_FRAC:
        notes.append(f"{who}has words that want {round(need * 100)}% of the panel")
    return nums, rejects, overs, notes


@tool
def plan_comic_page(
    page_num: int,
    grid_matrix: list,
    panel_plans: dict,
    page_goal: str = "",
    full_bleed: bool = False,
    manifest_path: str = "comic_manifest.json",
) -> str:
    """
    Plans a comic page ONLY after every panel ID has an explicit narrative beat and layout rationale.
    Validates contiguous panel rectangles, enforces aspect-ratio and dialogue-capacity sanity checks,
    saves an annotated wireframe PNG for VLM pacing verification, and updates comic_manifest.json.

    Page 0 with full_bleed=True is the issue cover: one `cover_splash` cell edge to edge, whose
    masthead/badge text goes in that page's `page_elements` and renders as page_00.pdf.

    Each panel comes out with the numbers that make it: `pdf_rect` where it lands on the sheet,
    `print_in` how big it prints, `frame_px`/`recommended_px` how big to draw it (its printed inches at
    PRINT_PPI, so the art is sharp where it is big and no more expensive than it needs to be where it
    is small), `fallback_px` the square version to fall back on, and `word_budget` how many words that
    much paper can actually hold.

    Args:
        page_num: Page number; 0 = cover.
        grid_matrix: 2D integer matrix of panel IDs (e.g. [[1, 1], [2, 3], [4, 4]], cover: [[1]]).
        panel_plans: Per-panel narrative intent, keyed by panel ID or given as a list in panel order.
            Write each plan as one compact string "beat_type | story_beat | dialogue_load", e.g.
            {"1": "establishing | Wide shot of <the setting>, <CHAR_01> small at left | light",
             "2": "dialogue_closeup | Close-up: <CHAR_01> glaring up, making the demand | heavy"}.
            The long form (a dict of beat_type/story_beat/dialogue_load) also works. dialogue_load may
            be omitted and defaults to "light".
        page_goal: 1-sentence dramatic goal or page-turn hook for this page.
        full_bleed: Drop margins and panel borders so one cell fills the trim (covers, splash pages).
        manifest_path: Path to comic_manifest.json.
    """
    if isinstance(grid_matrix, str):
        grid_matrix = json.loads(grid_matrix)
    if isinstance(panel_plans, str):
        panel_plans = json.loads(panel_plans)

    panel_ids_in_grid = sorted({pid for row in grid_matrix for pid in row if pid > 0})
    if isinstance(panel_plans, list):
        if len(panel_plans) != len(panel_ids_in_grid):
            return f"Error: {len(panel_plans)} plans for {len(panel_ids_in_grid)} panels. Pass one per panel ID in order."
        panel_plans = {str(pid): plan for pid, plan in zip(panel_ids_in_grid, panel_plans)}
    for p_key, plan in list(panel_plans.items()):
        if isinstance(plan, str):
            fields = [f.strip() for f in plan.split("|")]
            if len(fields) == 2:
                fields.append("light")
            if len(fields) != 3:
                return (
                    f"Error: panel '{p_key}' plan '{plan}' must be "
                    "'beat_type | story_beat | dialogue_load'."
                )
            panel_plans[p_key] = {
                "beat_type": fields[0],
                "story_beat": fields[1],
                "dialogue_load": fields[2] or "light",
            }

    rows = len(grid_matrix)
    cols = len(grid_matrix[0]) if rows > 0 else 0
    if rows == 0 or cols == 0:
        return "Error: grid_matrix cannot be empty."
    if any(len(r) != cols for r in grid_matrix):
        return "Error: All rows in grid_matrix must have equal column length."

    panel_ids = sorted({pid for row in grid_matrix for pid in row if pid > 0})
    if not panel_ids:
        return "Error: grid_matrix must contain at least one panel ID >= 1."

    # Verify every panel in grid_matrix has a complete narrative plan
    for pid in panel_ids:
        p_key = str(pid)
        if p_key not in panel_plans or not isinstance(panel_plans[p_key], dict):
            return (
                f"Error: Missing panel_plans entry for panel '{p_key}'. "
                "Every panel ID in grid_matrix must have beat_type, story_beat, and dialogue_load."
            )
        plan = panel_plans[p_key]
        if not str(plan.get("story_beat", "")).strip():
            return f"Error: Panel '{p_key}' has an empty story_beat. Describe the beat before choosing layout."
        btype = str(plan.get("beat_type", "")).strip()
        if btype not in VALID_BEAT_TYPES:
            return f"Error: Panel '{p_key}' has invalid beat_type '{btype}'. Must be one of {sorted(VALID_BEAT_TYPES)}."

    margin = 0.0 if full_bleed else MARGIN
    gutter = 0.0 if full_bleed else GUTTER
    usable_w = PAGE_W - (2 * margin) - ((cols - 1) * gutter)
    usable_h = PAGE_H - (2 * margin) - ((rows - 1) * gutter)
    cell_w = usable_w / cols
    cell_h = usable_h / rows

    panels_out = {}
    pacing_errors = []
    advisories = []  # worth saying, not worth rejecting the page for
    wireframe = np.full((int(PAGE_H), int(PAGE_W), 3), 245, dtype=np.uint8)

    # Header banner on wireframe showing page goal
    header_text = f"PAGE {page_num}: {page_goal}" if page_goal else f"PAGE {page_num} WIREFRAME"
    cv2.putText(wireframe, header_text[:62], (int(MARGIN), 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (40, 40, 40), 1)

    for pid in panel_ids:
        p_key = str(pid)
        plan = panel_plans[p_key]
        btype = plan["beat_type"].strip()
        story_beat = plan["story_beat"].strip()
        dload = str(plan.get("dialogue_load", "light")).strip().lower()

        coords = [(r, c) for r in range(rows) for c in range(cols) if grid_matrix[r][c] == pid]
        r_min, r_max = min(r for r, _ in coords), max(r for r, _ in coords)
        c_min, c_max = min(c for _, c in coords), max(c for _, c in coords)

        span_rows = r_max - r_min + 1
        span_cols = c_max - c_min + 1
        expected_count = span_rows * span_cols
        if len(coords) != expected_count:
            return f"Error: Panel {pid} is not a contiguous rectangle in grid_matrix."

        x0 = margin + c_min * (cell_w + gutter)
        y0 = margin + r_min * (cell_h + gutter)
        x1 = margin + (c_max + 1) * cell_w + c_max * gutter
        y1 = margin + (r_max + 1) * cell_h + r_max * gutter

        box_w = x1 - x0
        box_h = y1 - y0

        # Cinematography & pacing sanity checks
        if btype in ("establishing", "slapstick_wide") and box_w <= box_h:
            pacing_errors.append(
                f"Panel {pid} is '{btype}' (needs landscape width > height), but its box is {box_w:.0f}x{box_h:.0f} pts. "
                "Span it across multiple columns (e.g. [1, 1])."
            )
        if btype == "vertical_reveal" and box_h <= box_w:
            pacing_errors.append(
                f"Panel {pid} is 'vertical_reveal' (needs portrait height > width), but its box is {box_w:.0f}x{box_h:.0f} pts. "
                "Span it across multiple rows."
            )
        if btype == "climax_splash" and expected_count < 2:
            pacing_errors.append(
                f"Panel {pid} is 'climax_splash' but only occupies 1 grid cell. Span at least 2 cells for visual weight."
            )
        # What a panel can hold is decided by its paper, not by the label on it: the same three bubbles
        # that are comfortable in a quarter-page are unreadable in half one. Measured here because this
        # is the last moment the grid can still be changed.
        if "heavy" in dload:
            in2 = box_w * box_h / 5184.0
            dims = f"{box_w / 72:.1f}x{box_h / 72:.1f} in ({round(in2)} in²)"
            if in2 < SMALL_PANEL_IN2:
                pacing_errors.append(
                    f"Panel {pid} carries heavy dialogue (2-3 bubbles) in a {dims} panel. There is no "
                    "arrangement of three bubbles in that much paper that reads top to bottom: span the "
                    "panel across another cell, or split the exchange into two panels.")
            elif in2 < TWO_PERSON_IN2:
                advisories.append((pid, f"heavy dialogue in a {dims} panel, where two people talking "
                                        f"wants about {TWO_PERSON_IN2:.0f} in² for the bubbles to read "
                                        "in order"))

        # Every panel is drawn bigger than its frame and trimmed down to it. That is the whole trick
        # behind never losing a face to a crop: the cut only ever eats the outer bleed band, and the
        # composition the illustrator promised lives inside the middle of the canvas. The size comes
        # from the panel's printed inches, so a third-page panel stops paying for pixels it cannot show
        # and a full-width one stops printing soft.
        long_px = _long_px(box_w, box_h)
        frame_w, frame_h = _canvas(box_w, box_h, long_px)
        # Bigger than the frame it is cut from, always by a fifth of the frame: sizing this independently
        # would let a small panel land on the same /16 step twice and arrive with no bleed to slide.
        draw_w, draw_h = _canvas(box_w, box_h, int(max(frame_w, frame_h) * BLEED))
        # A thin panel drawn at its own ratio IS a thin picture, and a diffusion model composes a 4:1
        # letterbox by filling it edge to edge - which is how heads end up against the frame border
        # with no air for a caption and no slack to slide the frame into. So every panel carries a
        # square target too: the same scene with room on every side, to fall back on when the first
        # take has no lettering room. The frame is then a band cut out of the square, and where that
        # band sits is `frame_win_pct` - a number, not a re-draw.
        square = min(int(-(-max(frame_w, frame_h) * BLEED // 16) * 16), MAX_PX)

        panels_out[p_key] = {
            "beat_type": btype,
            "story_beat": story_beat,
            "dialogue_load": dload,
            "pdf_rect": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
            "print_in": [round(box_w / 72.0, 2), round(box_h / 72.0, 2)],
            "border": not full_bleed,
            "frame_px": [frame_w, frame_h],
            "recommended_px": [draw_w, draw_h],
            "fallback_px": [square, square],
            "raw_image": f"pages/page_{page_num:02d}_panel_{pid:02d}_raw.jpg",
            "final_image": f"pages/page_{page_num:02d}_panel_{pid:02d}_final.jpg",
            "grid_image": f"pages/page_{page_num:02d}_panel_{pid:02d}_grid.png",
            "cast": [],
            "face_boxes": [],
            "qc_flags": [],
            "baked_text": "",
            "lines": [],
            "elements": [],
        }

        # Draw panel box and narrative pacing labels onto wireframe
        cv2.rectangle(wireframe, (int(x0), int(y0)), (int(x1), int(y1)), (25, 25, 25), 2)
        cv2.putText(
            wireframe,
            f"P{pid}: {btype} ({frame_w}x{frame_h})",
            (int(x0) + 8, int(y0) + 22),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.48,
            (180, 30, 30),
            2,
        )
        cv2.putText(
            wireframe,
            f"Dialogue: {dload}",
            (int(x0) + 8, int(y0) + 42),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (20, 110, 40),
            1,
        )

        # Wrap story_beat inside the wireframe box so VLM can audit pacing visually
        max_chars = max(18, int((box_w - 16) / 6.5))
        wrapped = textwrap.wrap(story_beat, width=max_chars)[:5]
        for line_idx, line in enumerate(wrapped):
            ly = int(y0) + 64 + (line_idx * 16)
            if ly < int(y1) - 8:
                cv2.putText(wireframe, line, (int(x0) + 8, ly), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (50, 50, 50), 1)

    if pacing_errors:
        return "Layout Rejected — Fix Pacing Issues:\n- " + "\n- ".join(pacing_errors)

    os.makedirs("pages", exist_ok=True)
    wireframe_path = f"pages/page_{page_num:02d}_wireframe.png"
    cv2.imwrite(wireframe_path, wireframe)

    manifest = {}
    if os.path.exists(manifest_path):
        manifest = _load(manifest_path)

    pages = manifest.setdefault("pages", {})
    prev = pages.get(str(page_num), {})
    prev_panels = prev.get("panels", {})
    dropped = sum(len(p.get("elements", [])) for p in prev_panels.values())
    for pid, panel in panels_out.items():
        # `lines` authored right there in the plan, because a plan is the last moment the words are free
        # to change. A re-plan that does not repeat them keeps whatever the page already had.
        authored = _authored_lines(panel_plans.get(str(pid), {}).get("lines"))
        panel["lines"] = (authored if authored is not None
                          else prev_panels.get(pid, {}).get("lines", []))
        panel["face_boxes"] = prev_panels.get(pid, {}).get("face_boxes", [])
        # Who is on screen, not just who speaks: a reference sheet is an invitation, and the model
        # will draw every character it is given. Keep the authored cast, and make sure anyone with a
        # line survives a re-plan even if the cast list was written before the dialogue existed.
        listed = prev_panels.get(pid, {}).get("cast", [])
        if isinstance(listed, str):  # "CHAR_01, CHAR_02" is how edit_manifest stores it
            listed = [c.strip() for c in listed.split(",") if c.strip()]
        speaking = [l.get("speaker") for l in panel["lines"] if isinstance(l, dict) and l.get("speaker")]
        panel["cast"] = list(dict.fromkeys([c for c in listed if c] + [s for s in speaking if s]))
        # Requests about the drawing survive re-planning: an open redraw (the lettering does not fit
        # the composition), a split (the panel is holding two beats) or qc_flags (a bad arm) are not
        # the layout's to forget just because the grid changed.
        for key in ("redraw", "split", "qc_flags", "baked_text"):
            if key in prev_panels.get(pid, {}):
                panel[key] = prev_panels[pid][key]

    # How much of each panel its dialogue would eat, measured before anyone draws a line of it. Over half
    # the panel is words it is two beats wearing one frame; discovering that after the art costs a redraw,
    # so say it here where it costs a sentence.
    over, room = [], []
    for pid, panel in panels_out.items():
        nums, rejects, overs, notes = panel_word_report(panel["pdf_rect"], panel["lines"], pid)
        panel.update(nums)
        pacing_errors.extend(rejects)
        over.extend(overs)
        room.extend(notes)
    if pacing_errors:  # only measurable once the words were counted: size against who is talking
        return "Layout Rejected — Fix Pacing Issues:\n- " + "\n- ".join(pacing_errors)

    # The two rules about rhythm belong to the issue, not to a page, so they are read off the pages
    # already planned instead of off a table of numbers here: what a page is being repeated *with* is
    # in the manifest, and an issue of three-band pages is only visible across pages. Both are said
    # and never enforced - a splash, a montage, or a motif the book returns to on purpose is allowed.
    shape = grid_shape(grid_matrix)
    twins = sorted(int(pn) for pn, pg in pages.items()
                   if pn != str(page_num) and isinstance(pg, dict)
                   and grid_shape(pg.get("grid_matrix") or []) == shape)
    if twins and not full_bleed:
        advisories.append(("page", f"page {page_num} is the same page shape as page "
                                   f"{' and page '.join(str(t) for t in twins)} ({shape})"))
    if not full_bleed and len(panels_out) < PANELS_MIN:
        advisories.append(("page", f"{len(panels_out)} panels on the page"))
    if len(panels_out) > PANELS_MAX:
        advisories.append(("page", f"{len(panels_out)} panels on the page"))
    # Neither characters nor words are owed to a panel: the story gives them out. A page where every
    # panel talks is the shape a script with no silence in it makes, and it is worth one sentence, since
    # nothing else in the pipeline can see the difference between a page that chose that and a page that
    # drifted into it.
    talking = sum(1 for v in panels_out.values()
                  if any(str((l.get("text") if isinstance(l, dict) else l) or "").strip()
                         for l in v["lines"]))
    if not full_bleed and len(panels_out) > 1 and talking == len(panels_out):
        advisories.append(("page", f"all {talking} panels of the page carry words"))

    pages[str(page_num)] = {
        "page_goal": page_goal,
        "grid_matrix": grid_matrix,
        "wireframe": wireframe_path,
        "page_elements": prev.get("page_elements", []),
        "panels": panels_out,
    }

    _save(manifest_path, manifest)
    worth = [msg if pid == "page" else f"panel {pid}: {msg}" for pid, msg in advisories]

    # What the page is told, in the order it matters: the numbers first, then the advice that applies
    # to every page, then only what this one actually got wrong. Built as a list, so a sentence is
    # added, reworded or retired by editing one line instead of one more branch of a concatenation.
    says = [f"Planned Page {page_num}. Wireframe saved to {wireframe_path}. Panel targets: " + json.dumps(
        {k: {"recommended_px": v["recommended_px"], "fallback_px": v["fallback_px"],
              "frame_px": v["frame_px"], "print_in": v["print_in"], "beat": v["beat_type"],
              "cast": v["cast"]} for k, v in panels_out.items()}),
            (f" Draw each panel at its recommended_px (frame_px plus {round((BLEED - 1) * 100)}% of"
              " bleed): the frame is trimmed out of that, so keep the composition and every face inside"
              " the middle 80% and put nothing important near an edge. Those sizes are the panel's"
              f" printed inches at {PRINT_PPI:.0f} ppi, so a panel that fills the page is drawn far"
              " bigger than a third-page one - never substitute one panel's numbers for another's."
              " If a panel comes back with its heads against the top border, or the lettering notes say"
              " the panel has no room for words, re-render it at its fallback_px: a square drawing of"
              " the same scene, from which the frame is a band cut wherever the composition left air."
              " Where that band sits is the panel's frame_win_pct - slide it before asking for another"
              " take.")]
    # `cast` is not asked for here. A plan takes it from the speakers it was just given, and an empty
    # `cast` is a decision rather than a gap - a hand on a wheel, an empty corridor, an altar and a
    # sound are all panels, and a book needs several of them. The one real mismatch, a line whose
    # speaker never made the list, is written later through `edit_manifest`, which says so itself.
    if dropped:
        says.append(f" Re-planning dropped {dropped} lettering element(s) that were on the old panels.")
    if over:
        says.append(f" Over-dialogued: {'; '.join(over)}. More than half the room it has for words, or"
                    " more words than its printed size can hold (comic_rules.txt §4's 50-75 is the most"
                    " a full-size panel should carry, and a smaller panel holds proportionally less)."
                    " This is two beats wearing one frame: cut lines, or plan one more panel and give"
                    " each bubble its own image.")
    if room:
        says.append(f" Wrong shape for the words: {'; '.join(room)}. A panel's size decides what it can"
                    f" hold: two people talking want at least ~{TWO_PERSON_IN2:.0f} in² of paper (a"
                    f" full-width strip or a third of the page) so both bubbles read in order, and a"
                    f" panel under ~{SMALL_PANEL_IN2:.0f} in² is one line, a reaction, an insert or a"
                    " sound effect; a bubble over 35 words wants splitting into linked bubbles, one idea"
                    " each. Span the panel across a cell, or cut the page into more panels - do not"
                    " shrink the type to make it fit.")
    says.append(discoveries_for("page_layout", plan_tokens(grid_matrix, panels_out, full_bleed)))
    if worth:
        says.append(f" Worth knowing: {'; '.join(worth)}. Nothing here stops the page - it is what the"
                    f" book's own rules (comic_rules.txt §1: {PANELS_MIN} to {PANELS_MAX} panels on a"
                    " standard page, panel shapes varied for pacing) and the plain arithmetic of the page"
                    " measure it at. A repeated shape is answered by another rhythm from the table in the"
                    " layout skill; a thin page by cutting the exchange into one more panel; a page where"
                    " every panel talks by giving one of them to the picture alone, which is usually the"
                    " beat the reader remembers. Or leave it, if that is the page the story asked for.")
    return "".join(says)
