import hashlib
import json
import os
import runpy
import fitz  # PyMuPDF
from PIL import Image
from smolagents import tool

from . import comic_shapes as shapes
from .discoveries import discoveries_for, panel_tokens
from .manifest_edit import _load, _save

PAGE_W = 477.0
PAGE_H = 738.0


def _planned_zoom(pinfo: dict) -> float:
    """The default frame window: exactly the planned `frame_px` of the drawing, no more.

    The plan draws at `recommended_px` = `frame_px` plus bleed precisely so that the bleed falls OUTSIDE
    frame - that margin is what makes sliding or zooming a pose later a data edit. If the plan does not
    say, the whole drawing is shown and there is nothing to slide into.
    """
    fp = pinfo.get("frame_px")
    wp = pinfo.get("recommended_px")
    if not (fp and wp and len(fp) == 2 and len(wp) == 2 and wp[0]):
        return 1.0
    return max(0.4, min(1.0, float(fp[0]) / float(wp[0])))


def panel_pdf_path(page_num: int, panel_num) -> str:
    """Where a panel's own PDF lives: one complete panel - art, dialogue, narrator boxes, sound
    effects - that the page render can drop straight into its box."""
    return f"pages/page_{int(page_num):02d}_panel_{int(panel_num):02d}.pdf"


def panel_stamp(pinfo: dict) -> str:
    """Fingerprint of everything a panel PDF is built from: its artwork file and the numbers that place
    it. The page render recomputes it, so a panel edited after being rendered is named instead of
    quietly assembled from a stale sheet."""
    src = str(pinfo.get("final_image") or "")
    src = src if src and os.path.exists(src) else ""
    mtime = os.path.getmtime(src) if src else 0.0
    fields = {k: pinfo.get(k) for k in ("pdf_rect", "fit", "fit_anchor", "frame_zoom",
                                        "frame_win_pct", "border")}
    raw = json.dumps([src, round(mtime, 4), fields], sort_keys=True, default=str)
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def panel_geometry(pinfo: dict, final: fitz.Rect) -> dict:
    """The rects one panel is built from, in the panel's own working space (1 unit = 1 art pixel).

    `canvas` is the whole drawing - panels are always drawn bigger than their frame so the extra is
    bleed - and `crop` is the part of it that IS the panel, which is what gets scaled into `final`
    when the page is assembled. Keeping the crop in the drawing's own units is the whole point: the
    panel PDF is bigger than the layout, lettering is clipped by the crop for free, and repositioning
    art inside a frame is a number in the manifest rather than new artwork.

    `frame_win_pct` states the window outright (percent of the drawing); otherwise it is `frame_zoom`
    of the largest window with the frame's proportions, in the MIDDLE of the drawing - which is where
    the plan tells the artist to keep the composition, and what makes centring right: faces sit inside
    the frame instead of being sawn off by its edge. `fit_anchor` ('top', 'bottom', 'left', 'right')
    pushes the window to an edge instead, for a drawing whose subject deliberately hugs one.
    """
    src = str(pinfo.get("final_image") or "")
    w = h = 0.0
    if src and os.path.exists(src):
        try:
            with Image.open(src) as im:
                w, h = (float(im.size[0]), float(im.size[1]))
        except (OSError, ValueError):
            w = h = 0.0
    if not (w and h):
        planned = pinfo["recommended_px"]
        if planned and len(planned) == 2:
            w, h = float(planned[0]), float(planned[1])
    if not (w and h):  # nothing drawn yet: the panel is its box and there is no bleed to speak of
        return {"canvas": fitz.Rect(0, 0, final.width, final.height),
                "crop": fitz.Rect(0, 0, final.width, final.height),
                "final": fitz.Rect(final), "art_px": None, "scale": 1.0}

    ratio = final.width / final.height
    win = pinfo.get("frame_win_pct")
    if (isinstance(win, (list, tuple)) and len(win) == 4
            and all(isinstance(v, (int, float)) for v in win) and win[2] > win[0] and win[3] > win[1]):
        x0, y0, x1, y1 = (float(v) for v in win)
        crop = fitz.Rect(x0 / 100.0 * w, y0 / 100.0 * h, x1 / 100.0 * w, y1 / 100.0 * h)
    else:
        zoom = float(pinfo.get("frame_zoom") or _planned_zoom(pinfo))
        cw = min(w, h * ratio) * zoom  # the largest window with the frame's proportions, then zoomed
        ch = min(h, w / ratio) * zoom
        anchor = str(pinfo.get("fit_anchor", "center")).lower()
        ox = {"left": 0.0, "right": w - cw}.get(anchor, (w - cw) / 2.0)
        oy = {"top": 0.0, "bottom": h - ch}.get(anchor, (h - ch) / 2.0)
        crop = fitz.Rect(ox, oy, ox + cw, oy + ch)
    crop = crop & fitz.Rect(0, 0, w, h)
    return {"canvas": fitz.Rect(0, 0, w, h), "crop": crop, "final": fitz.Rect(final),
            "art_px": (int(w), int(h)), "scale": final.width / crop.width if crop.width else 1.0}


def _draw_panel_art(page: fitz.Page, pinfo: dict, panel_rect: fitz.Rect, pid,
                    window: fitz.Rect | None = None) -> list:
    """Puts a panel's artwork in its box without distortion, preferring a trim over a stretch.

    `fit` on the panel selects the behaviour: "cover" (default) trims the overflow so the art fills
    the frame, "contain" letterboxes the whole image inside it, "stretch" reproduces the old habit
    of pulling the pixels to size. Panels are drawn at `recommended_px` - larger than the frame,
    with the composition kept inside the middle of the canvas - so a trim only ever cuts bleed. When
    the art has none of that margin, the trim still keeps the top and gives up the bottom, because
    that is where faces are, and the note asks for the panel's own `recommended_px` rather than
    mangling the composition.
    """
    notes: list[str] = []
    src = pinfo.get("final_image")
    if not (src and os.path.exists(src)):
        return [f"missing image '{src}'."]
    mode = str(pinfo.get("fit", "cover")).lower()
    try:
        with Image.open(src) as im:
            w, h = im.size
    except OSError as exc:
        return [f"cannot read '{src}' ({exc})."]
    if window is not None:
        # The panel is its own page: the frame is a window cut out of the drawing, so nothing needs
        # re-encoding to fit - trimming is what the window is for. Only the two modes that ask for
        # something a window cannot do are honoured here, by how the drawing is laid down.
        fr = window.width / window.height
        if mode == "stretch":
            page.insert_image(window, filename=src, keep_proportion=False)
            notes.append(f'fit: "stretch" pulls a {w}x{h} drawing into a frame of {round(fr, 2)}:1, so '
                         f"circles come out as eggs - draw at "
                         f"{pinfo.get('recommended_px', 'the planned')} px and let the frame cut the rest")
            return notes
        if mode == "contain":
            # Nothing may be cut, so the whole drawing goes inside the frame and the frame keeps the
            # paper where the drawing does not reach it.
            page.insert_image(window, filename=src, keep_proportion=True)
            notes.append(f"art is {w}x{h} and the frame is {round(fr, 2)}:1, so the drawing is "
                         f"letterboxed inside it - draw at "
                         f"{pinfo.get('recommended_px', 'the planned')} px to fill the frame")
            return notes
        page.insert_image(panel_rect, filename=src, keep_proportion=True)
        seen = (window & panel_rect).get_area() / float(panel_rect.get_area() or 1)
        if abs((w / h) / fr - 1.0) > 0.02 and seen < 0.995:
            notes.append(f"art is {w}x{h} ({round(w / h, 2)}:1) but this frame is {round(fr, 2)}:1, so "
                         f"{round((1 - seen) * 100)}% of the drawing lies outside the window - draw at "
                         f"{pinfo.get('recommended_px', 'the planned')} px with the composition and the "
                         f"faces inside the middle 80%, so the window only clips bleed")
        return notes
    return notes  # a panel page always passes its window; the whole-sheet path is gone



def _pct_to_rect(px0: float, py0: float, pw: float, ph: float, rect_pct: list) -> fitz.Rect:    return fitz.Rect(
        px0 + (rect_pct[0] / 100.0) * pw,
        py0 + (rect_pct[1] / 100.0) * ph,
        px0 + (rect_pct[2] / 100.0) * pw,
        py0 + (rect_pct[3] / 100.0) * ph,
    )

ALIGNMENTS = {"left": fitz.TEXT_ALIGN_LEFT, "center": fitz.TEXT_ALIGN_CENTER, "right": fitz.TEXT_ALIGN_RIGHT}
BOXED_STYLES = ("speech", "thought", "whisper", "shout", "caption", "plain_text")
INSET = shapes.TEXT_INSET
DIALOGUE_STYLES = shapes.DIALOGUE_STYLES
TYPE_CEILING = shapes.TYPE_CEILING  # house size for dialogue / thought / narrator type


def _bold_sibling(font_path: str | None):
    """The heavy face that sits next to the body font, for SFX and display type."""
    if not font_path:
        return None
    for name in ("comicbd.ttf", "arialbd.ttf", "impact.ttf"):
        candidate = os.path.join(os.path.dirname(font_path), name)
        if os.path.exists(candidate):
            return name[: -len(".ttf")], candidate
    return None


HOUSE_FONT = shapes.HOUSE_FONT  # bold Comic, the same face the planner measured the words in


def _render_element(page: fitz.Page, el: dict, px0: float, py0: float, pw: float, ph: float,
                    font_name: str, font_path: str | None, placed: list, display=None):
    """Draws one page-level element - masthead, tagline, badge, page number, a caption or a shape
    across the gutter - and returns (notes, placed_pct). Panels are never drawn here: their lettering
    arrives drawn in the art, so this is the only text the page render still sets itself.
    """
    notes: list[str] = []
    report: dict = {}
    if not isinstance(el, dict):
        return [f"element {str(el)[:60]} is not an object. Write it as "
                f'{{"style": ..., "text": ..., "tail_tip_pct": [x, y]}}.'], None
    style = str(el.get("style", "speech"))
    if style == "narrator":  # how the layout agent writes a caption box; same shape, same drawing
        style = "caption"
    text = str(el.get("text", ""))
    # American lettering convention: hand-set dialogue is uppercase. The manifest keeps the
    # author's wording; "case": "as_written" opts an element out of the transform.
    if el.get("case", "upper") == "upper" and style in shapes.UPCASED_STYLES:
        text = text.upper()
    fill = tuple(el.get("fill", [1.0, 0.96, 0.75] if style == "caption" else [1.0, 1.0, 1.0]))
    stroke = tuple(el.get("stroke", [0.0, 0.0, 0.0]))
    text_color = tuple(el.get("text_color", [0.0, 0.0, 0.0]))
    # Reading type has one house size and it is a ceiling: dialogue, thought and narrator text are
    # cut to the same size so the page reads in one voice. Smaller is fine (a tight panel steps down
    # on its own), bigger is not. Display lettering - a sound effect, a shout that names its own
    # face, cover type - is exempt, because that is art rather than words to read.
    reading = style in shapes.READING_STYLES  # by style, not by face: naming a font is not an invitation
    asked = float(el.get("font_size", TYPE_CEILING if reading else 9.0))
    if reading and asked > TYPE_CEILING:
        # Clamped quietly: a note on every element would drown the notes that mean something, and the
        # manifest records the truth in `used_font_size`, which is where anyone checking would look.
        # Display type - sfx, shout, cover lettering - is exempt and deliberately so: an effect is drawn
        # with an outline, and an outline only reads at size, so a sound effect has to be big.
        asked = TYPE_CEILING
        el["used_font_size"] = asked
    fsize = asked
    opacity = float(el.get("fill_opacity", 1.0))
    rotate = int(el.get("rotate", 0))
    align = ALIGNMENTS.get(str(el.get("align", "")).lower(), None)
    if el.get("font"):  # per-element display face (cover mastheads); ignored if the TTF is missing
        el_font_path = el.get("font_path")
        if not el_font_path or os.path.exists(el_font_path):
            font_name = str(el["font"])
            font_path = el_font_path or font_path
    elif display and style in ("sfx", "shout"):
        # Sound effects and exclamations want the heavy companion face, not the body font.
        font_name, font_path = display
    font = shapes.get_font(font_path)
    bounds = fitz.Rect(px0, py0, px0 + pw, py0 + ph)

    def pct(rect: fitz.Rect) -> list:
        return [round((rect.x0 - px0) / pw * 100, 1), round((rect.y0 - py0) / ph * 100, 1),
                round((rect.x1 - px0) / pw * 100, 1), round((rect.y1 - py0) / ph * 100, 1)]

    if style not in BOXED_STYLES and style != "sfx":
        return [f"unknown style '{style}'. Use speech, thought, whisper, shout, caption, sfx or plain_text."], None

    # ---- sound effects: display lettering, drawn straight onto the art
    if style == "sfx":
        if not text:
            return [], None
        start = el.get("start_pct") or el.get("center_pct")
        if not start and el.get("rect_pct"):
            r = _pct_to_rect(px0, py0, pw, ph, el["rect_pct"])
            start = [(r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2]
        if not start:
            return ["sfx needs center_pct, start_pct or rect_pct."], None
        pt = (px0 + start[0] / 100 * pw, py0 + start[1] / 100 * ph)
        outline = tuple(el["outline_color"]) if el.get("outline_color") else (0.0, 0.0, 0.0)
        shadow = tuple(el["shadow_color"]) if "shadow_color" in el else (0.15, 0.15, 0.15)
        if el.get("path_end_pct"):
            e = el["path_end_pct"]
            box = shapes.draw_sfx_path(page, text, pt,
                                       (px0 + e[0] / 100 * pw, py0 + e[1] / 100 * ph),
                                       font_name, font_path, font, fsize,
                                       float(el.get("fontsize_end", max(fsize * 0.6, 8.0))),
                                       float(el.get("arc_height", -30.0)), text_color, outline, bounds=bounds)
        else:
            w = shapes.text_width(text, fsize, font, font_name)
            shapes.draw_outlined_text(page, (pt[0] - w / 2, pt[1] + fsize * 0.32), text, font_name,
                                      font_path, fsize, float(el.get("angle", 0.0)), text_color, outline,
                                      shadow, max(1.4, fsize * 0.07))
            box = fitz.Rect(pt[0] - w / 2, pt[1] - fsize, pt[0] + w / 2, pt[1] + fsize * 0.4)
        if not bounds.contains(box):
            notes.append(f"sfx '{text[:16]}' reaches {(pct(box))} which is outside the panel")
        return notes, pct(box)

    # ---- the box: either authored, or derived from the words and the tail anchor
    tip = None
    if el.get("tail_tip_pct"):
        tip = (px0 + el["tail_tip_pct"][0] / 100 * pw, py0 + el["tail_tip_pct"][1] / 100 * ph)

    if el.get("rect_pct"):
        rect = _pct_to_rect(px0, py0, pw, ph, el["rect_pct"])
        wrapped = text
        if style in INSET:
            # A hand-set box is a promise about the page, not about MuPDF's maths: pack the words
            # into it, and if they still cannot fit, grow the box rather than lose a word.
            ix, iy = INSET[style]
            inner_w = max(rect.width * (1 - 2 * ix) - 2.0, 12.0)
            # A line the box cannot hold is not one line. Measured as the writer broke it, three lines
            # of twenty characters look like they fit at the requested size; drawn, MuPDF breaks each
            # one and the block comes out six lines tall, which is how a small panel ends up with a
            # bubble a third of its height. So the box's own width is what the words are measured
            # against before any type size is chosen.
            # Where a planner sized this box it already recorded the breaks it measured the shape with,
            # and those breaks came out of this box's own width - so they are the shape that was scored,
            # and printing anything else would draw a panel nobody priced. Where no one planned the box,
            # the writer's own line breaks are the promise and the test below is what catches a box that
            # cannot hold them. Either way the note now means drift, not "the copy was reflowed".
            planned = el.get("plan")
            breaks = planned.get("line_breaks") if isinstance(planned, dict) else None
            source = ("\n".join(str(b) for b in breaks) if breaks else text)
            widest = max((shapes.text_width(ln, fsize, font, font_name)
                          for ln in source.splitlines()), default=0.0)
            if widest > inner_w:
                # Those breaks are gone now, whatever shape the words end up in: the box cannot hold
                # them, so the words are handed over unbroken and the width below chooses their breaks.
                # Re-breaking them here first would leave a block of part-lines that every later stage
                # would have to mistake for breaks the writer meant.
                source = " ".join(text.split())
                notes.append(f"the authored line breaks run wider than the box at {fsize:g} pt, so they "
                             f"were re-broken to the width the box actually has")
            fsize, wrapped = shapes.pack_text(
                source, inner_w, max(rect.height * (1 - 2 * iy), 8.0), font, font_name, fsize,
                min_size=shapes.MIN_FONT,
                shape="diamond" if style in shapes.DIAMOND_STYLES else "block")
            inner_h = rect.height * (1 - 2 * iy)
            need = shapes.text_block_height(fsize, len(wrapped.splitlines()), font, font_name)
            if need > inner_h:
                was = rect.height
                # Grow the box to hold its words, then slide it back so the words - not the box - are
                # what stays inside the frame. The panel clips the shape, so its edge may hang over.
                grew = fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + need / max(1 - 2 * iy, 0.3))
                rect = shapes.text_room(grew, bounds, (ix, iy))
                notes.append(f"the authored box needed {round(rect.height - was)} pt more height for "
                             f"{fsize:g} pt type - widen rect_pct or split the line")
    elif style in ("speech", "thought", "whisper", "shout"):
        center = el.get("center_pct")
        if not tip and not center:
            return [f"'{text[:24]}' needs tail_tip_pct (a point just outside the speaker's mouth) "
                    f"or center_pct (where the bubble should sit)."], None
        # With only a center to go on, size the shape above a stand-in anchor, then slide the
        # finished box so its middle lands on that point. A real tail anchor always wins.
        anchor = tip if tip else (px0 + float(center[0]) / 100 * pw,
                                  py0 + float(center[1]) / 100 * ph + 36.0)
        rect, wrapped = shapes.compute_bubble_rect(text, anchor, bounds, font, fsize,
                                                   "above" if not tip else el.get("direction", "above"),
                                                   float(el.get("tail_length", 32.0)),
                                                   el.get("max_chars"),
                                                   placed, font_name=font_name, inner=INSET[style],
                                                   report=report, max_frac=el.get("max_frac"),
                                                   puff=shapes.THOUGHT_PUFF if style == "thought" else 0.0,
                                                   side=str(el.get("side", "")))
        if tip:
            tip = shapes.ensure_external_tip(rect, tip, bounds)
        else:
            moved = fitz.Rect(rect)
            moved += (px0 + float(center[0]) / 100 * pw - (moved.x0 + moved.x1) / 2,
                      py0 + float(center[1]) / 100 * ph - (moved.y0 + moved.y1) / 2,
                      px0 + float(center[0]) / 100 * pw - (moved.x0 + moved.x1) / 2,
                      py0 + float(center[1]) / 100 * ph - (moved.y0 + moved.y1) / 2)
            rect = shapes.text_room(moved, bounds, INSET[style])
            notes.append(f"'{text[:24]}' sits at center_pct with no tail_tip_pct, so nothing points "
                         f"to a speaker")
    elif style == "caption":
        rect, wrapped = shapes.compute_caption_rect(text, bounds, font, fsize,
                                                    el.get("corner", "top-left"),
                                                    el.get("max_chars"), font_name=font_name,
                                                    placed=placed, report=report,
                                                    max_frac=el.get("max_frac"))
        if report.get("slot"):
            # The box is readable either way, so this is information, not a complaint: the author picked
            # a corner, the drawing disagreed, and only the author can settle it for good.
            notes.append(f"the caption left its authored '{el.get('corner', 'top-left')}' corner for the "
                         f"flatter art at {report['slot']} - say so by deleting `corner` (the tool then "
                         f"chooses) or by moving the art")
    else:  # plain_text needs an explicit box: it is page furniture
        return ["style 'plain_text' needs rect_pct (it has no words-derived shape)."], None

    # A hand-authored box may run off the frame on purpose - the panel clips it. Its words may not:
    # slide the box the smallest distance that brings the text back inside, leaving the shape itself
    # free to overhang.
    if el.get("rect_pct") and style in INSET:
        ix, iy = INSET[style]
        words = fitz.Rect(rect.x0 + rect.width * ix, rect.y0 + rect.height * iy,
                          rect.x1 - rect.width * ix, rect.y1 - rect.height * iy)
        if not bounds.contains(words):
            rect = shapes.text_room(rect, bounds, (ix, iy))
            notes.append("the authored rect_pct let its words reach past the frame, so the box was "
                         "slid back inside (the shape itself still hangs over) - move rect_pct to fix")

    # Type flexes so the shape can stay small: the authored font_size is a ceiling, not a demand.
    if report.get("font_size") and report["font_size"] != fsize:
        notes.append(f"type set {fsize:g} -> {report['font_size']:g} pt to keep the shape small; "
                     f"shorten the line, or raise max_frac for a bigger bubble at bigger type")
        fsize = report["font_size"]
        el["used_font_size"] = fsize
    if report.get("lines_rebroken") or report.get("reflowed"):
        how = []
        if report.get("lines_rebroken"):
            how.append(f"the {el.get('max_chars')}-character line length was let go")
        if report.get("reflowed"):
            how.append("the lines were broken narrower, so the bubble stands taller and leaves the "
                       "space beside it to the reply")
        notes.append(f"no room for this shape as written without burying another bubble's words: "
                     f"{' and '.join(how)}. Nothing was dropped; shorten the line to get the authored "
                     "breaks back")
    if report.get("oversize"):
        notes.append(f"'{text[:24]}' needs more of the panel than the budget allows even at "
                     f"{fsize:g} pt: split the line across two bubbles or set a smaller font_size")

    # ---- the shape
    if style in ("speech", "whisper"):
        shapes.draw_speech(page, rect, tip, fill, stroke, dashed=(style == "whisper"), bounds=bounds)
    elif style == "thought":
        rect = shapes.draw_thought(page, rect, tip, fill, stroke)
    elif style == "shout":
        shapes.draw_shout(page, rect, fill, stroke, int(el.get("spikes", 14)))
        if tip:
            shapes.draw_speech(page, rect, tip, fill, stroke, bounds=bounds)
    elif style == "caption":
        shapes.draw_caption(page, rect, fill, stroke, opacity)

    # A thought cloud inks outside its own box, so what later shapes must dodge is the cloud.
    ink = rect
    if style == "thought":
        r = max(rect.width, rect.height) * shapes.THOUGHT_PUFF
        ink = fitz.Rect(rect.x0 - r, rect.y0 - r, rect.x1 + r, rect.y1 + r)

    if not text:
        placed.append(ink)
        return notes, pct(rect)

    if style == "caption":
        pad_x, pad_y = float(el.get("text_inset_px", 10.0)), float(el.get("text_inset_py", 7.0))
        t_rect = fitz.Rect(rect.x0 + pad_x, rect.y0 + pad_y, rect.x1 - pad_x, rect.y1 - pad_y)
    else:
        ix, iy = INSET[style]
        t_rect = fitz.Rect(rect.x0 + rect.width * ix, rect.y0 + rect.height * iy,
                           rect.x1 - rect.width * ix, rect.y1 - rect.height * iy)
    if el.get("text_inset_pct"):
        i = float(el["text_inset_pct"]) / 100
        t_rect = fitz.Rect(rect.x0 + rect.width * i, rect.y0 + rect.height * i,
                           rect.x1 - rect.width * i, rect.y1 - rect.height * i)

    # ---- the words: shrink until MuPDF draws every one of them, so nothing is ever dropped
    if el.get("outline_color"):
        out_col = tuple(el["outline_color"])
        off = float(el.get("outline_width", 1.2))
        for dx, dy in [(-off, 0), (off, 0), (0, -off), (0, off)]:
            page.insert_textbox(fitz.Rect(t_rect.x0 + dx, t_rect.y0 + dy, t_rect.x1 + dx, t_rect.y1 + dy),
                                wrapped, fontsize=fsize, fontname=font_name,
                                **({"fontfile": font_path} if font_path else {}),
                                align=align or fitz.TEXT_ALIGN_CENTER, color=out_col, rotate=rotate)
    used, fits = shapes.fit_textbox(page, t_rect, wrapped, font_name, font_path, fsize,
                                    align if align is not None else (
                                        fitz.TEXT_ALIGN_LEFT if style == "caption" else fitz.TEXT_ALIGN_CENTER),
                                    text_color, rotate=rotate)
    if not fits:
        # Last resort, mainly for hand-set rect_pct boxes: keep the box and the words, re-break the
        # lines to the width the box actually has. A word is never dropped, whatever was authored.
        align2 = align if align is not None else (
            fitz.TEXT_ALIGN_LEFT if style == "caption" else fitz.TEXT_ALIGN_CENTER)
        retry = shapes.wrap_text_px(" ".join(text.split()), max(t_rect.width - 2.0, 12.0),
                                    font, used, font_name)
        used, fits = shapes.fit_textbox(page, t_rect, retry, font_name, font_path, used, align2,
                                        text_color, rotate=rotate)
        if fits:
            notes.append(f"'{text[:24]}' was re-broken to fit the box at {used} pt - the authored "
                         f"line breaks are too wide for it")
    if not fits:
        notes.append(f"'{text[:24]}' still does not fit at {used} pt - shorten the line or widen the box")
    elif used < fsize:
        hint = "widen rect_pct" if el.get("rect_pct") else "add a line break or lower max_chars"
        notes.append(f"type shrank {fsize} -> {used} pt to fit; {hint}")

    placed.append(ink)
    if report.get("overlaps"):
        notes.append(f"'{text[:22]}' has no free space here and overlaps a neighbour - shorten the "
                     "line, lower max_chars, or move it aside")
    elif report.get("overhang"):
        notes.append(f"'{text[:22]}' had no room left on the page, so it bleeds past the frame "
                     "(the clip trims the shape, never the words) - move it inward, or shorten the "
                     "line, if you want it wholly inside the page")
    return notes, pct(rect)


@tool
def render_comic_page(
    page_num: int,
    manifest_path: str = "comic_manifest.json",
    font_path: str = HOUSE_FONT,
    custom_script_path: str = "",
) -> str:
    """
    Assembles a comic page from finished panels and writes it to vector PDF plus a 150 DPI PNG preview.

    Each panel is placed from its own PDF (`pages/page_XX_panel_YY.pdf`, built by `render_comic_panel`)
    into its `pdf_rect`, scaled from its working size. A panel arrives with its lettering already drawn
    in the art - dialogue, thought clouds, narrator boxes and sound effects are part of the picture - so
    this tool draws nothing of a panel itself. A panel with no PDF, or whose PDF predates an edit to its
    artwork, is named so you can finish that panel and render again.

    Only page-level furniture is drawn here: `page_elements`, at 0-100% of the page - mastheads, page
    numbers, cover type, a bleed of colour across the gutter. Frames are stroked after each panel is
    placed so the border covers the trimmed edge. `pdf_rect` decides where a panel sits and how big it
    prints; anything else about the page is in the panel.

    An `elements` list left on a panel by an older manifest is ignored, not an error: nothing is drawn
    from it and the page still assembles. Where a page-level element landed is written back to it as
    `placed_pct` - derived, read-only, for inspection. Also accepts `custom_script_path` defining
    `draw_custom(page, page_data)`.

    Args:
        page_num: Page number to render (0 = cover).
        manifest_path: Path to comic_manifest.json.
        font_path: Path to TTF comic font (falls back to Helvetica if missing).
        custom_script_path: Optional workspace Python file defining `draw_custom(page, page_data)`.
    """
    if not os.path.exists(manifest_path):
        return f"Error: {manifest_path} not found."

    manifest = _load(manifest_path)

    page_data = manifest.get("pages", {}).get(str(page_num))
    if not page_data:
        return f"Error: Page {page_num} not found in manifest."

    doc = fitz.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)

    use_custom_font = os.path.exists(font_path)
    font_name = "comic" if use_custom_font else "helv"
    active_font_path = font_path if use_custom_font else None
    display = _bold_sibling(active_font_path)  # Comic Sans Bold for SFX and exclamations
    warnings = []

    # 1. Drop each finished panel into its box. A panel PDF carries its own artwork - with its dialogue,
    #    narrator boxes and sound effects already drawn in it - and its own page box as the clip, so
    #    assembling a page is placing pages: no re-drawing, and nothing to look at except the panels
    #    that are not finished yet. `pdf_rect` alone decides where a panel sits and how big it prints.
    incomplete: list[str] = []
    for pid, pinfo in page_data["panels"].items():
        px0, py0, px1, py1 = pinfo["pdf_rect"]
        panel_rect = fitz.Rect(px0, py0, px1, py1)
        pdf = panel_pdf_path(page_num, pid)
        if not os.path.exists(pdf):
            incomplete.append(str(pid))
            warnings.append(f"Panel {pid}: no {pdf}. Work it to completion with "
                            f"render_comic_panel(page_num={page_num}, panel_num={pid}) before assembling "
                            "this page.")
            continue
        if pinfo.get("final_image") and not os.path.exists(pinfo["final_image"]):
            # The manifest says this panel has art and the disk disagrees, which happens whenever a run
            # is stopped between writing the path and writing the pixels. Nothing downstream can tell
            # that from art that really exists, so say it here rather than draw a blank frame - and say
            # it before the staleness check, since re-rendering cannot fix a missing drawing.
            incomplete.append(str(pid))
            warnings.append(f"Panel {pid}: `final_image` points at {pinfo['final_image']}, which does not "
                            f"exist - the art was never written. Draw it with the illustrator, then "
                            f"render_comic_panel(page_num={page_num}, panel_num={pid}).")
        elif pinfo.get("panel_stamp") != panel_stamp(pinfo):
            incomplete.append(str(pid))
            warnings.append(f"Panel {pid}: {pdf} is stale - its artwork changed after it "
                            f"was rendered. Re-run render_comic_panel(page_num={page_num}, "
                            f"panel_num={pid}); what follows shows the panel as it was rendered, not as "
                            "it is written now.")
        with fitz.open(pdf) as sub:
            page.show_pdf_page(panel_rect, sub, 0)  # the panel's own page box is the clip
        if pinfo.get("border", True):
            page.draw_rect(panel_rect, color=(0, 0, 0), width=2.0)
        for flag in pinfo.get("qc_flags") or []:
            warnings.append(f"Panel {pid}: still flagged - {flag}. The page can be assembled, but the "
                            "drawing needs another pass before this page belongs in the book.")
        for key in ("split", "redraw"):
            if pinfo.get(key):
                warnings.append(f"Panel {pid}: still carrying {key} - {pinfo[key].get('reason')}")

    # 2. Draw page-level elements (0..100% of the full page: headers, cover type, gutter bubbles)
    page_boxes: list = []
    for el in page_data.get("page_elements", []):
        notes, where = _render_element(page, el, 0.0, 0.0, PAGE_W, PAGE_H, font_name, active_font_path,
                                       page_boxes, display)
        for note in notes:
            warnings.append(f"Page-level: {note}")
        if isinstance(el, dict) and where:
            el["placed_pct"] = where

    # 3. Optional escape hatch: run custom PyMuPDF drawing hook if provided
    script_to_run = custom_script_path or page_data.get("custom_script", "")
    if script_to_run and os.path.exists(script_to_run):
        ns = runpy.run_path(script_to_run)
        if "draw_custom" in ns and callable(ns["draw_custom"]):
            ns["draw_custom"](page, page_data)

    pdf_path = f"pages/page_{page_num:02d}.pdf"
    png_path = f"pages/page_{page_num:02d}_preview.png"
    os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
    doc.save(pdf_path)
    page.get_pixmap(dpi=150).save(png_path)
    doc.close()

    # Record where the layout engine actually put every shape, so the next inspection round can see it.
    _save(manifest_path, manifest)

    status = f"Rendered {pdf_path} and {png_path}."
    if incomplete:
        status += (f" INCOMPLETE: panel{'s' if len(incomplete) > 1 else ''} "
                   f"{', '.join(incomplete)} of page {page_num} "
                   f"{'were' if len(incomplete) > 1 else 'was'} not placed - work "
                   "them to completion with render_comic_panel and render this page again.")
    if warnings:
        status += " LAYOUT NOTES: " + " | ".join(warnings)
    # What the pipeline already knows about assembling pages of this shape, printed where it gets read.
    status += discoveries_for("director", ["page", "assembly"] +
                              [t for q in page_data["panels"].values() for t in panel_tokens(q)])
    return status
