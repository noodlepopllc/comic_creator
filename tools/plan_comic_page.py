import json
import os
import re
import textwrap
import cv2
import numpy as np
from smolagents import tool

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
MODEL_GRID = 32      # the model rounds BOTH axes up to this, so a planned size off it is not the size you get
BLEED = 1.2          # panels are drawn 20% larger than their frame so a trim only ever cuts bleed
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

def _snap(val: float, step: int = MODEL_GRID) -> int:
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
    """The canvas on the model's own size grid that keeps this panel's aspect as closely as possible.

    SenseNova rounds both axes UP to a multiple of MODEL_GRID, so a size planned off that grid is not
    the size that comes back: a panel planned at 1264x992 (its ratio exactly, on the old /16 grid)
    arrived as 1280x992 and the assembler refused a 1.6% aspect miss against the frame. Planning on the
    grid means the drawing returns exactly as asked, and the search below is what finds the grid size
    whose ratio still matches the frame. FLUX only asked for multiples of 16; a coarse step or a
    minimum applied to both axes is what once cut 46% of a drawing - and a character's chin - out of a
    wide strip. A ratio the renderer matches within 2% is a panel that is never cropped at all.
    """
    ratio = box_w / box_h
    target = int(max(64, min(cap, long_side)))
    best = None
    for long_px in range(max(MODEL_GRID, target - 160), min(cap, target + 256) + 1, MODEL_GRID):
        w, h = (long_px, long_px / ratio) if box_w >= box_h else (long_px * ratio, long_px)
        w, h = _snap(w), _snap(h)
        err = abs((w / h) / ratio - 1.0)
        if best is None or err < best[0]:
            best = (err, w, h)
    return best[1], best[2]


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
    is small), and `fallback_px` the square version to fall back on. The panel is drawn WITH its
    lettering in the picture, so nothing here measures words against the paper: a panel's `lines` are the
    dialogue the art has to carry, not copy to be set into a box afterwards.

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
        # What a panel is good FOR is decided by its paper, not by the label on it: the same exchange
        # that is comfortable in a quarter-page is unreadable in half one. Measured here because this
        # is the last moment the grid can still be changed.
        if "heavy" in dload:
            in2 = box_w * box_h / 5184.0
            dims = f"{box_w / 72:.1f}x{box_h / 72:.1f} in ({round(in2)} in²)"
            if in2 < SMALL_PANEL_IN2:
                pacing_errors.append(
                    f"Panel {pid} carries heavy dialogue (2-3 spoken lines) in a {dims} panel, which is"
                    " a size for one line, a reaction or an insert: span the panel across another cell,"
                    " or split the exchange into two panels.")
            elif in2 < TWO_PERSON_IN2:
                advisories.append((pid, f"heavy dialogue in a {dims} panel, where two people talking "
                                        f"wants about {TWO_PERSON_IN2:.0f} in² for both speakers to read"
                                        " in order"))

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
        # with no air around them and no slack to slide the frame into. So every panel carries a
        # square target too: the same scene with room on every side, to fall back on when the first
        # take has no room in it. The frame is then a band cut out of the square, and where that
        # band sits is `frame_win_pct` - a number, not a re-draw.
        square = min(int(-(-max(frame_w, frame_h) * BLEED // MODEL_GRID) * MODEL_GRID), MAX_PX)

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
            "raw_image": f"pages/page_{page_num:02d}_panel_{pid:02d}_raw.png",
            "final_image": f"pages/page_{page_num:02d}_panel_{pid:02d}_final.png",
            "cast": [],
            "face_boxes": [],
            "qc_flags": [],
            "baked_text": "",
            "lines": [],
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
        # Requests about the drawing survive re-planning: an open redraw (the composition is in the
        # way), a split (the panel is holding two beats) or qc_flags (a bad arm) are not
        # the layout's to forget just because the grid changed.
        for key in ("redraw", "split", "qc_flags", "baked_text"):
            if key in prev_panels.get(pid, {}):
                panel[key] = prev_panels[pid][key]

    # How much paper each panel's dialogue wants is no longer measured here: the panel is drawn with its
    # lettering already in it, so the words are a property of the picture, not of a box placed over it.
    # What is still checked is the grid itself - who is talking against how much paper they were given.
    if pacing_errors:  # size against who is talking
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
              " If a panel comes back with its heads against the top border, or the drawn-in words have"
              " no room to breathe, re-render it at its fallback_px: a square drawing of"
              " the same scene, from which the frame is a band cut wherever the composition left air."
              " Where that band sits is the panel's frame_win_pct - slide it before asking for another"
              " take.")]
    # `cast` is not asked for here. A plan takes it from the speakers it was just given, and an empty
    # `cast` is a decision rather than a gap - a hand on a wheel, an empty corridor, an altar and a
    # sound are all panels, and a book needs several of them. The one real mismatch, a line whose
    # speaker never made the list, is written later through `edit_manifest`, which says so itself.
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
