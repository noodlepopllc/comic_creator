import hashlib
import json
import math
import os
import runpy
import fitz  # PyMuPDF
from PIL import Image, ImageFilter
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
    """Fingerprint of everything a panel PDF is built from: its artwork file and every lettering
    field. The page render recomputes it, so a panel edited after being rendered is named instead of
    quietly assembled from a stale sheet."""
    src = str(pinfo.get("final_image") or "")
    src = src if src and os.path.exists(src) else ""
    mtime = os.path.getmtime(src) if src else 0.0
    fields = {k: pinfo.get(k) for k in ("pdf_rect", "elements", "bubbles", "captions", "face_boxes",
                                        "fit", "fit_anchor", "frame_zoom", "frame_win_pct", "border")}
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
    ratio = panel_rect.width / panel_rect.height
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


BACK_OF_HEAD = ("back", "rear", "behind", "away", "turned")


def _face_entry(b) -> list | None:
    """One `face_boxes` entry as [x0, y0, x1, y1] plus, for a head turned away from the reader, "back".

    The record is four numbers, and `edit_manifest` only turns a comma string into numbers when every
    chunk is a number, so `"34, 8, 62, 42, back"` arrives as the string the illustrator wrote. Both
    shapes mean the same thing here.
    """
    if isinstance(b, str):
        chunks = [c.strip() for c in b.split(",") if c.strip()]
    elif isinstance(b, (list, tuple)):
        if any(isinstance(c, str) and "," in c for c in b):  # one entry that arrived split across items
            return _face_entry(",".join(str(c) for c in b))
        chunks = list(b)
    else:
        return None
    nums, flags = [], []
    for c in chunks:
        if isinstance(c, (int, float)):
            nums.append(float(c))
            continue
        # A string chunk is either a coordinate that arrived as text or a word describing the head.
        # Guessing from the type alone used to put every coordinate of a written entry into `flags`,
        # which left `nums` empty and the caller to fall back to the string's characters: the crash
        # came back as `unsupported operand type(s) for /: 'str' and 'float'`.
        txt = str(c).strip()
        try:
            nums.append(float(txt))
        except ValueError:
            flags.append(txt.lower())
    if len(nums) != 4:
        return None
    return nums + ["back"] if any(f in BACK_OF_HEAD for f in flags) else nums


INK_SIDE = 16        # the frame read as a 16x16 grid: one cell per 1/16 of the panel's width
_ink_cache: dict = {}


def art_ink(src: str, crop=None, side: int = INK_SIDE) -> list:
    """How busy the drawing is in each cell of the frame window: 0.0 flat wall, 1.0 packed with line.

    This is the panel's own pixels rather than a note about them, and it exists because everything the
    layout otherwise knows about a drawing comes from `face_boxes` - heads, and nothing else. The flat
    stretch of wall between two characters is the best space in the panel and, until something looked
    at the pixels, entirely invisible to it: a caption written for the corner the artist filled with a
    coat landed on the coat. Only the frame window is sampled, so a panel that is a window slid around
    a bigger drawing is measured where the reader actually sees it.

    Quietness is a PREFERENCE and nothing more: a face still outranks a flat wall every time, and a panel
    of flat art is left exactly where it was authored. Cached per file - it is the same answer for every
    element on the panel, and decoding a 2K JPEG per bubble costs more than it informs.
    """
    try:
        key = (src, os.stat(src).st_mtime_ns, tuple(crop) if crop else None)
    except OSError:
        return []                        # art not written yet: place on faces alone, exactly as before
    if key in _ink_cache:
        return _ink_cache[key]
    try:
        with Image.open(src) as im:
            if crop is not None:
                box = ((crop.x0, crop.y0, crop.x1, crop.y1) if hasattr(crop, "x0")
                       else tuple(int(v) for v in crop))
                im = im.crop(box)
            # One pixel inwards, because FIND_EDGES reports the edge of the picture itself as the
            # strongest line in it. Measured that way, every flat panel looks busiest at its own border
            # and the corners a caption wants are the first thing ruled out.
            w, h = im.size
            inner = im.crop((1, 1, max(w - 1, 2), max(h - 1, 2)))
            cells = inner.convert("L").filter(ImageFilter.FIND_EDGES).resize((side, side), Image.BOX)
        vals = list(cells.getdata())
    except (OSError, ValueError, IndexError):
        return []
    # Absolute, not relative to the busiest cell: an edge map is a gradient magnitude, and dividing by
    # the panel's loudest line would let one bright highlight declare the entire drawing quiet. Measured
    # against real pages, a flat wall averages ~10 of these and drawing ~25-90, so the scale that puts
    # the split at BUSY_ART is the one that gets used everywhere rather than one that changes per panel.
    grid = [[min(1.0, vals[i * side + j] / shapes.INK_REF) for j in range(side)] for i in range(side)]
    _ink_cache.clear()                   # one panel at a time; the page never needs the last one's map
    _ink_cache[key] = grid
    return grid


def _face_rects(pinfo: dict, px0: float, py0: float, pw: float, ph: float) -> list:
    """A panel's `face_boxes` as keep-out rectangles. Accepts [[x0,y0,x1,y1], ...] or, as it comes from
    `edit_manifest("pages.1.panels.2.face_boxes", "30, 8, 62, 42")`, one bare [x0,y0,x1,y1].

    An entry flagged `back` is left out on purpose. The keep-out exists so the reader can read a face -
    an expression, an eye-line - and the back of a head carries neither, which is why lettering has
    crossed over-the-shoulder shots for a century. Protecting it anyway is what tells a letterer to
    redraw a panel that was already right.
    """
    boxes = pinfo.get("face_boxes") or []
    if (isinstance(boxes, (list, tuple)) and len(boxes) == 4
            and all(isinstance(v, (int, float)) for v in boxes)):
        boxes = [boxes]
    out = []
    for b in boxes:
        entry = _face_entry(b)
        if entry is None or "back" in entry[4:]:
            continue
        out.append(_pct_to_rect(px0, py0, pw, ph, entry[:4]))
    return out


def _pct_to_rect(px0: float, py0: float, pw: float, ph: float, rect_pct: list) -> fitz.Rect:    return fitz.Rect(
        px0 + (rect_pct[0] / 100.0) * pw,
        py0 + (rect_pct[1] / 100.0) * ph,
        px0 + (rect_pct[2] / 100.0) * pw,
        py0 + (rect_pct[3] / 100.0) * ph,
    )

ALIGNMENTS = {"left": fitz.TEXT_ALIGN_LEFT, "center": fitz.TEXT_ALIGN_CENTER, "right": fitz.TEXT_ALIGN_RIGHT}
# Words that give a `qc_flags` entry away as a lettering job wearing a drawing job's clothes.
LETTERING_WORDS = ("tail", "bubble", "lettering", "lettering fix", "font", "caption", "rect_pct",
                   "text", "type ", "kerning", "placement")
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


def _silent(pinfo: dict) -> str:
    """Why this panel would print without words, or "" if it would say what it has to say.

    `lines` are what the page_layout authored; `elements` are what the letterer drew. A panel with the
    first and not the second is half finished, and it is the easy half to mistake for finished: the art
    looks done, the render reports no verdicts, and the page comes out silent. So say it in words.
    """
    said = [ln for ln in (pinfo.get("lines") or [])
            if str((ln.get("text") if isinstance(ln, dict) else ln) or "").strip()]
    drawn = [e for e in (pinfo.get("elements") or [])
             if str((e.get("text") if isinstance(e, dict) else "") or "").strip()]
    if said and not drawn:
        return (f"{len(said)} line{'s' if len(said) > 1 else ''} of dialogue authored and no bubble "
                f"drawn on the panel - it is silent. ")
    return ""


def _render_element(page: fitz.Page, el: dict, px0: float, py0: float, pw: float, ph: float,
                    font_name: str, font_path: str | None, placed: list, display=None,
                    faces: list | None = None, probe: dict | None = None,
                    order_from: tuple | None = None, ink=None):
    """Draws one element inside a panel. Returns (notes, placed_pct) - notes are anything the
    letterer must know (shrunk type, a box that had to dodge a neighbour, dropped words).

    `faces` are keep-out rectangles: a face is the one thing lettering never sits on, so placement
    dodges them like any other occupied box and says so in the notes when it cannot.

    `probe` collects what the panel's lettering needed, for the layout verdict: where the shapes
    originally asked to sit (`wanted`, before anything was dodged), what the words cost at the size
    they were written for (`need`, `needs`), and whether anything had to be sacrificed (`crowded`
    for shared rims, `blocked` for a covered face or words).

    `order_from` is the centre of the speech bubble placed before this one, so dialogue keeps
    reading top to bottom instead of jumping back up the panel.
    """
    notes: list[str] = []
    report: dict = {}
    faces = [f for f in (faces or []) if isinstance(f, fitz.Rect)]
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
        cover = shapes.face_cover(box, faces)
        if cover > shapes.FACE_COVER_MAX:
            notes.append(f"sfx '{text[:16]}' covers {round(cover * 100)}% of a face - an effect belongs "
                         f"in the scene and crossing an edge is fine, but it should not hide someone. "
                         f"Walk start_pct or path_end_pct along the panel edge, away from the face_boxes")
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
                                                   keepout=faces, side=str(el.get("side", "")),
                                                   order_from=order_from, ink=ink)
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
                                                    max_frac=el.get("max_frac"), keepout=faces,
                                                    ink=ink)
        if report.get("slot"):
            # The box is readable either way, so this is information, not a complaint: the author picked
            # a corner, the drawing disagreed, and only the author can settle it for good.
            notes.append(f"the caption left its authored '{el.get('corner', 'top-left')}' corner for the "
                         f"flatter art at {report['slot']} - say so by deleting `corner` (the tool then "
                         f"chooses) or by moving the art")
    else:  # plain_text needs an explicit box: it is page furniture
        return [f"style 'plain_text' needs rect_pct (it has no words-derived shape)."], None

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

    # What these words would cost the panel at the size they were written for, which is the honest
    # measure of a mostly-words panel: shrinking the type makes the box smaller only by making the
    # page harder to read. The panel loop adds these up and asks for another panel if it tops half.
    if probe is not None and style in DIALOGUE_STYLES:
        need = shapes.lettering_frac(text, bounds, style=style, font=font,
                                     fontsize=asked, font_name=font_name,
                                     inner=INSET[style], max_chars=el.get("max_chars"),
                                     puff=shapes.THOUGHT_PUFF if style == "thought" else 0.0)
        probe["need"] = probe.get("need", 0.0) + need
        probe.setdefault("needs", []).append(need)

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

    # A thought cloud inks outside its own box, so what later bubbles must dodge is the cloud.
    ink = rect
    if style == "thought":
        r = max(rect.width, rect.height) * shapes.THOUGHT_PUFF
        ink = fitz.Rect(rect.x0 - r, rect.y0 - r, rect.x1 + r, rect.y1 + r)

    # A face is the one thing lettering never hides. Placement already tried to dodge every face_boxes
    # rectangle, so landing on one means there was nowhere else to go - and only a HIDDEN face counts:
    # a rim clipping a cheek is ordinary lettering, and a tail always ends inside the box because that
    # is where the mouth is, so the tail is never measured at all.
    cover = shapes.face_cover(rect, faces)
    if cover > shapes.FACE_COVER_MAX:
        on_face = next((f for f in faces if shapes.face_cover(rect, [f]) > shapes.FACE_COVER_MAX), None)
        if probe is not None:
            probe["blocked"] = True
        notes.append(f"'{text[:24]}' covers {round(cover * 100)}% of the face at {pct(on_face)} - it is "
                     f"mostly hidden. Move its tail_tip_pct or center_pct into the clear space, or "
                     f"split the line into two bubbles")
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
    if probe is not None and report.get("wanted"):
        probe["wanted"].append(fitz.Rect(report["wanted"]))
    if report.get("words_obscured"):
        if probe is not None:
            probe["blocked"] = True
        notes.append(f"'{text[:22]}' found no arrangement that keeps every face clear AND every word "
                     "readable - the drawing is the problem, not the lettering (see this panel's verdict)")
    elif report.get("overlaps"):
        if probe is not None:
            probe["blocked"] = True
        notes.append(f"'{text[:22]}' has no free space here and overlaps a neighbour - shorten the "
                     "line, lower max_chars, move tail_tip_pct, or split this panel's dialogue up")
    elif report.get("overhang"):
        notes.append(f"'{text[:22]}' had no room left on the panel, so it bleeds past the frame "
                     "(the clip trims the shape, never the words) - move tail_tip_pct inward, or "
                     "shorten the line, if you want it wholly inside the panel")
    elif report.get("crowded"):
        notes.append(f"'{text[:22]}' shares the panel edge with a neighbour so that no face is covered "
                     "and no word is hidden - the rims touch, the type does not. A second take of this "
                     "panel with a different pose would let both sit apart")
    # `report["moved"]` on its own is not a note: the shape was nudged clear of a neighbour, which is
    # the solver doing its job, and where it landed is already written in `placed_pct`. No edit improves
    # on that, and a sentence with no edit attached is an invitation to render the panel again.
    return notes, pct(rect)

def to_frame_pt(geo: dict, pt: list) -> list:
    """One point of the drawing as a point of the frame. See `to_frame_pct`."""
    canvas, crop = geo.get("canvas"), geo.get("crop")
    if not (canvas and crop and canvas.width and canvas.height and crop.width and crop.height):
        return [round(float(pt[0]), 2), round(float(pt[1]), 2)]
    return [round((float(pt[0]) / 100.0 * canvas.width - crop.x0) / crop.width * 100, 2),
            round((float(pt[1]) / 100.0 * canvas.height - crop.y0) / crop.height * 100, 2)]


def to_frame_pct(geo: dict, pct: list) -> list:
    """A percentage of the DRAWING re-expressed as a percentage of the FRAME.

    Everything a letterer places is relative to the frame, but the keep-out zones come from looking at
    the drawing itself, and the frame is only a window onto it. Converting is what stops a bubble's
    keep-out box sitting on empty sky after a panel has been zoomed or slid.
    """
    entry = _face_entry(pct) or list(pct)
    return to_frame_pt(geo, entry[:2]) + to_frame_pt(geo, entry[2:4]) + [t for t in entry[4:]
                                                                         if isinstance(t, str)]


def lettering_limit_for(page_data: dict, manifest: dict) -> float:
    """How much of a panel its speech bubbles may cover before it is two beats rather than one. The
    style bible or the page can raise the ceiling; see a panel's `split`."""
    bible = manifest.get("style_bible")
    return float(page_data.get("max_lettering_frac")
                 or (isinstance(bible, dict) and bible.get("max_lettering_frac"))
                 or shapes.PANEL_LETTERING_FRAC)


def compose_lettering(spage: fitz.Page, pinfo: dict, pw: float, ph: float, font_name: str,
                      font_path: str | None, display: str | None, limit: float,
                      geo: dict | None = None) -> list[str]:
    """Draws one panel's lettering - dialogue, thought, narrator boxes, sound effects - onto `spage`,
    a page that is exactly the panel's frame in final points, and returns the notes for THIS panel.

    Everything about a panel that a person would judge lives here: the shapes themselves, each
    element's `placed_pct`, the panel's `lettering_frac` / `dialogue_need`, and its verdict - `split`
    when the words are worth another panel, `redraw` when the drawing is what is in the way. The panel
    tool calls it to build one panel's PDF; the page render never does, because by then every panel is
    supposed to be finished already.
    """
    notes: list[str] = []
    # Each panel keeps its own list of occupied boxes so later bubbles are nudged clear of earlier
    # ones. Faces are keep-out zones, not neighbours: a face is never covered. They are read off the
    # drawing, so when the frame is a window onto part of it they are converted into frame space.
    boxes = pinfo.get("face_boxes") or []
    # One bare box written straight onto the panel is a list of four numbers, not a list of entries -
    # but a list of entries is only a list of entries if each one parses. Telling them apart by the type
    # of the first item mistakes `["34, 8, 62, 42", "12, 56, 38, 82, back"]` for one enormous face.
    if boxes and _face_entry(boxes) is not None:
        boxes = [boxes]
    if geo is not None and boxes:
        boxes = [to_frame_pct(geo, b) for b in boxes if _face_entry(b) is not None]
    # What the drawing itself offers: where the art is flat enough to type on. Heads were the whole
    # picture until this existed, which is how a panel with a bare wall between two characters still
    # had its caption dropped on a torso.
    ink = art_ink(str(pinfo.get("final_image") or ""), geo.get("crop") if geo else None)
    face_rects = _face_rects({"face_boxes": boxes}, 0.0, 0.0, pw, ph)
    # How much clear air the drawing left above the highest head, in frame %. The top of a panel is
    # where a caption and the first bubble go, so this is the one thing about a panel that lettering
    # cannot create - only cut somewhere else. Recorded because it is the first thing to look at when
    # a panel is told it has no room for words.
    air = min((f.y0 for f in face_rects if f.height > 0), default=None)
    pinfo["headroom_pct"] = round(air / ph * 100, 1) if air is not None else None
    placed: list = []

    elements = list(pinfo.get("elements", []))
    for b in pinfo.get("bubbles", []):
        elements.append({"style": b.get("style", "speech"), **b})
    for cap in pinfo.get("captions", []):
        elements.append({"style": "caption", **cap})

    probe: dict = {"wanted": [], "blocked": False}
    # Reading order and painting order are different jobs and the panel needs both. The words were put
    # down reading downward, so every bubble is still told where the one before it landed - that is what
    # keeps a page reading top to bottom. What gets PAINTED first is the other end of the panel: the
    # lowest shape goes down first, so a tail reaching up from a low bubble cannot end up laid across a
    # higher bubble's box. That is the one layering mistake a reader notices, and it is fixed by the
    # order the shapes are drawn in, not by anything the lettering can nudge.
    preds: dict = {}
    y_of: dict = {}
    last_said = None  # centre of the bubble before this one, so dialogue reads downward
    for i, el in enumerate(elements):
        preds[i] = last_said
        box_pct = el.get("rect_pct") or el.get("placed_pct") if isinstance(el, dict) else None
        if box_pct:
            box = _pct_to_rect(0.0, 0.0, pw, ph, box_pct)
            y_of[i] = (box.y0 + box.y1) / 2.0
            if str(el.get("style")) in DIALOGUE_STYLES:
                last_said = ((box.x0 + box.x1) / 2.0, (box.y0 + box.y1) / 2.0)
        else:
            # Nothing decides where this one goes until it is drawn, so it keeps the manifest's order:
            # an unplaced shape must not be reordered by a guess at its height.
            y_of[i] = -float(i)
    for i in sorted(range(len(elements)), key=lambda k: -y_of[k]):
        el = elements[i]
        el_notes, where = _render_element(spage, el, 0.0, 0.0, pw, ph, font_name, font_path,
                                         placed, display, face_rects, probe, preds[i], ink)
        notes.extend(el_notes)
        if isinstance(el, dict) and where:
            el["placed_pct"] = where

    # The two rules, checked against the finished panel instead of trusted: no face hidden, and no
    # shape obscures anyone's words. Shapes hanging off the frame is fine, and so is a rim crossing the
    # edge of a face - the test is whether the face is still mostly there, not whether a box touched.
    lettered = [e for e in elements if isinstance(e, dict) and e.get("placed_pct")]
    ink = [(_pct_to_rect(0.0, 0.0, pw, ph, e["placed_pct"]),
            INSET.get(str(e.get("style")), (0.1, 0.12))) for e in lettered]
    for i, (box_i, inner_i) in enumerate(ink):
        if shapes.face_cover(box_i, face_rects) > shapes.FACE_COVER_MAX:
            probe["blocked"] = True
        for box_j, inner_j in ink[i + 1:]:
            if (box_i.intersects(shapes.text_area(box_j, inner_j))
                    or box_j.intersects(shapes.text_area(box_i, inner_i))):
                probe["blocked"] = True

    # A tail is the one part of a bubble a person still aims by hand, and nothing above measures it. It
    # does not have to land on a mouth - it has to make the speaker obvious - and the two ways it fails
    # that are invisible to every other rule here. Said here rather than parked in `qc_flags`, because a
    # flag is the illustrator's box for drawing problems and a lettering fix filed there can never be
    # routed to anybody who can close it.
    if face_rects:
        by_speaker: dict = {}
        aimed: list = []

        def _pct(pt):
            return f"[{round(pt[0] / pw * 100)}, {round(pt[1] / ph * 100)}]"

        for e in lettered:
            tip = e.get("tail_tip_pct")
            if str(e.get("style")) not in DIALOGUE_STYLES or not isinstance(tip, (list, tuple)):
                continue
            verdict, hit = shapes.tail_aim(tip, e.get("placed_pct"), face_rects, pw, ph)
            said = str(e.get("text", ""))[:24]
            face = hit[0] if isinstance(hit, tuple) else hit
            if str(e.get("speaker") or ""):
                by_speaker.setdefault(str(e["speaker"]), []).append(face)
            if verdict == "away":
                aimed.append(f"the tail of '{said}' points at nobody - the nearest head is at "
                             f"{_pct(shapes.head_of(face_rects[hit]))} and nothing along the tail leads "
                             "there, so end its tail_tip_pct beside that head or turn the tail toward it. "
                             "Near a face and pointing at it is enough; it need not touch the face")
            elif verdict == "shared":
                aimed.append(f"the tail of '{said}' ends between the heads at "
                             f"{_pct(shapes.head_of(face_rects[hit[0]]))} and "
                             f"{_pct(shapes.head_of(face_rects[hit[1]]))}, so either person could be "
                             "speaking - move its tail_tip_pct onto the head of whoever says the line")
        for spk, hits in by_speaker.items():
            if len(hits) > 1 and len(set(hits)) > 1:
                aimed.append(f"{len(hits)} bubbles are {spk}'s but their tails end at {len(set(hits))} "
                             f"different heads - one speaker, one head: point both tips at the same face, "
                             "or give one of the lines to the other speaker")
        # Only on a panel that passed the two rules. A blocked panel is already being told its drawing
        # is in the way, and a displaced bubble's tail is not the thing to fix first.
        if not probe.get("blocked"):
            notes.extend(aimed)

    # How much of the panel the words ate. Two measures of the same question: what the bubbles cover
    # on the page now, and what they would need at the size the writer asked for (the budget may have
    # squeezed the type to make the shape small, which reads as a smaller box only by becoming hard to
    # read). Past HALF the panel is words it is two beats wearing one frame, so it asks for a panel.
    on_page = shapes.union_area([b for (b, _), e in zip(ink, lettered)
                                 if str(e.get("style")) in DIALOGUE_STYLES]) / (pw * ph)
    # A panel's faces are not room the words can use, so the honest denominator for the verdict is the
    # space the drawing left them: a panel that is 15% faces can carry 15% fewer words than an empty
    # one, and reading the ratio against the whole panel hides that until the bubbles are already on
    # top of each other.
    letterable = max(1.0 - shapes.union_area(face_rects) / (pw * ph), 0.35)
    pinfo["lettering_frac"] = round(on_page, 3)
    pinfo["dialogue_need"] = round(probe.get("need", 0.0), 3)
    pinfo["letterable_pct"] = round(letterable * 100, 1)
    frac = max(on_page, probe.get("need", 0.0)) / letterable
    # How many WORDS the panel carries, from comic_rules.txt §4 (25-35 a bubble, 50-75 a panel). This is
    # the measure area cannot supply: a small panel holding six short bubbles can cover 15% of itself and
    # still be nothing but type, because the panel is only two inches wide. Recorded on the panel so the
    # count is reviewable in the manifest rather than only on the page.
    spoken = [e for e in elements if isinstance(e, dict) and str(e.get("style")) in DIALOGUE_STYLES]
    pinfo["words"] = sum(shapes.word_count(e.get("text")) for e in spoken)
    for el in spoken:
        n = shapes.word_count(el.get("text"))
        if n > shapes.WORDS_BUBBLE[1]:
            notes.append(f"a {n}-word bubble is over the {shapes.WORDS_BUBBLE[1]} the rules allow "
                         f"(comic_rules.txt §4: 25-35): split it into two linked bubbles, one idea each")
    over_words = pinfo["words"] > shapes.WORDS_PANEL[1]
    if shapes.WORDS_PANEL[0] < pinfo["words"] <= shapes.WORDS_PANEL[1]:
        notes.append(f"{pinfo['words']} words is at the top of what one panel should carry "
                     f"(comic_rules.txt §4: 50-75) - the next panel in the scene would carry some of it")
    air = pinfo.get("headroom_pct")
    if air is not None and air < 12 and (probe.get("blocked") or frac > shapes.LETTERING_WARN_FRAC):
        # The panel is short of room because the drawing is short of air, not because the lettering is
        # badly behaved. Name the two fixes in the order they cost: move the frame, then re-cut the
        # panel from a square drawing of the same scene.
        room = (f", and this drawing has {round(geo['crop'].y0)} px of canvas above the frame already"
                if geo and geo["crop"].y0 > 1 else "")
        notes.append(f"the art leaves only {air}% of clear air above the highest head, and the top of "
                     f"the panel is where the first bubble and any caption belong{room}: raise the "
                     f"frame's lower edge with frame_win_pct, or re-render this panel at its "
                     f"fallback_px (square) and cut the band through the faces so the air is real")
    if frac > limit or over_words:
        pinfo.pop("redraw", None)  # no re-draw makes room for twice a panel's worth of words
        pinfo["split"] = _lettering_split(frac, limit, lettered, probe.get("needs", []),
                                          by_words=shapes.WORDS_PANEL if over_words else None)
        notes.append(f"{pinfo['split']['reason']}. {pinfo['split']['ask']}")
        if probe.get("need", 0.0) / letterable > limit:
            # Worth saying once and plainly, because this is the verdict an agent can chase forever. The
            # measure here is what the words need at the size they were written for, which no placement
            # and no font size can reduce: nudging a bubble and re-rendering returns the same answer,
            # which is how a panel ends up being rendered thirty times over.
            notes.append("this verdict comes from the copy, not the lettering: at the size the words "
                         "were written for they alone want more than half this panel's room, so "
                         "rect_pct, frame_win_pct and font_size cannot move it - cut a line or give the "
                         "exchange its own panel, and do not re-render until you have")
    else:
        pinfo.pop("split", None)
        # How crowded the panel is comes back as `lettering_frac` / `dialogue_need`, and that is enough.
        # Sentencing a passing panel to "cut a line" was a note no edit could silence - the panel had
        # already passed - and an agent will happily spend twenty renders trying to. When the panel does
        # fail, the ladder below says the same thing at the point it is worth acting on.
        advice = _lettering_redraw(pw, ph, probe)
        if advice and probe.get("blocked") and frac > shapes.LETTERING_WARN_FRAC:
            # The panel proved it rather than being judged by a threshold: every arrangement the two
            # rules allow still covers a face or buries a word, AND the words want more than a third
            # of the room. A second take at the same size will not open that much more air, so this is
            # two beats wearing one frame and the page_layout should cut it in two.
            pinfo["split"] = _lettering_split(frac, limit, lettered, probe.get("needs", []))
            pinfo.pop("redraw", None)
            notes.append(f"no arrangement keeps every face clear and every word readable, and the "
                         f"words want {round(frac * 100)}% of the room: {pinfo['split']['reason']}. "
                         f"{pinfo['split']['ask']}")
        elif advice:
            pinfo["redraw"] = advice
            notes.append(f"the drawing is what is in the way - {advice['reason']}. {advice['ask']}. "
                         f"Keep these zones clear: {advice['quiet_zones_pct']}.")
        else:
            pinfo.pop("redraw", None)
    verdict = "split" if pinfo.get("split") else "redraw" if pinfo.get("redraw") else "clean"
    past, states = _attempt_record(pinfo, verdict, frac)
    notes.extend(_escalation(pinfo, geo, verdict, past, states[0]))
    return notes


def _attempt_record(pinfo: dict, verdict: str, frac: float) -> tuple[list, list]:
    """What this panel has already been asked to do about its lettering, and what it has not.

    A render that fails says so, and the next agent tries something. The failure mode that costs a day
    is the same verdict arriving thirty times while someone nudges one bubble's rect_pct by 2% each
    round. So every render leaves a fingerprint of the inputs it used next to the verdict it gave, and
    the difference between two fingerprints names the lever that was pulled between them: a new take of
    the art, a slid frame, cut copy, or a nudge. Anything still unpulled is listed in the order it
    costs, and anything already pulled is not repeated.
    """
    els = [e for e in (pinfo.get("elements") or []) if isinstance(e, dict)]
    art = str(pinfo.get("final_image") or "")
    here = {
        "stamp": panel_stamp(pinfo),
        "art": round(os.path.getmtime(art), 4) if art and os.path.exists(art) else 0.0,
        "win": json.dumps(pinfo.get("frame_win_pct"), sort_keys=True),
        "text": hashlib.sha1(" ".join(str(e.get("text", "")) for e in els).encode()).hexdigest()[:8],
        "els": hashlib.sha1(json.dumps(els, sort_keys=True, default=str).encode()).hexdigest()[:8],
        "verdict": verdict, "frac": round(frac, 3),
    }
    past = [h for h in (pinfo.get("lettering_tries") or []) if isinstance(h, dict)]
    if past and past[-1]["stamp"] == here["stamp"]:
        past[-1] = {**here, "repeats": past[-1].get("repeats", 1) + 1}  # same inputs, same answer
    else:
        past.append(here)
    past = past[-12:]
    pinfo["lettering_tries"] = past

    pulled = set()
    for a, b in zip(past, past[1:]):
        if a["art"] != b["art"]:
            pulled.add("art")
        if a["win"] != b["win"]:
            pulled.add("slide")
        if a["text"] != b["text"]:
            pulled.add("cut")
        elif a["els"] != b["els"]:
            pulled.add("nudge")
    fails = sum(h.get("repeats", 1) for h in past if h["verdict"] != "clean")
    return past, [{"pulled": pulled, "same": bool(past and past[-1].get("repeats")),
                   "fails": fails, "verdict": verdict}]


def _escalation(pinfo: dict, geo, verdict: str, past: list, state: dict) -> list:
    """The ladder of fixes nobody has pulled yet, cheapest first, as notes for the agent to read."""
    pulled, same, fails = state["pulled"], state["same"], state["fails"]
    if verdict == "clean" or (len(past) < 2 and not same):
        return []
    n_rep = past[-1].get("repeats", 1)
    lead = (f"this panel has been rendered {sum(h.get('repeats', 1) for h in past)} times and still "
            f"reads {verdict}"
            + (f" ({fails} of them failing the same way)" if fails > 1 else "")
            + (f" - the last {n_rep} attempts used inputs identical to the previous one, so re-rendering "
               f"without changing anything cannot change the answer" if same else "") + ".")
    tried = [n for n, k in (("a new take of the art", "art"), ("sliding frame_win_pct", "slide"),
                            ("cutting the copy", "cut"), ("moving the shapes", "nudge"))
             if k in pulled]
    lead += " Tried so far: " + (", ".join(tried) if tried else "nothing but re-rendering") + "."
    ladder, n = [], 0
    if "slide" not in pulled and geo is not None:
        slack = round(min(geo["canvas"].height - geo["crop"].height,
                          geo["canvas"].width - geo["crop"].width))
        if slack > 8:
            n += 1
            ladder.append(f"{n}) slide the frame instead of the words: this drawing has {slack} px of "
                          "canvas outside the frame, so a different frame_win_pct is a different "
                          "picture with no re-draw")
    if "nudge" not in pulled or "art" not in pulled:
        n += 1
        ladder.append(f"{n}) delete the caption/bubble's rect_pct (or its `corner`) and let the solver "
                      "place it in whatever space the art left empty, wherever that is")
    if "art" not in pulled and pinfo.get("fallback_px"):
        n += 1
        ladder.append(f"{n}) re-render this panel at its fallback_px {pinfo['fallback_px']} (square) "
                      "and cut the frame band out of that - a thin frame drawn thin has no air in it")
    if "cut" not in pulled and pinfo.get("dialogue_need", 0) > shapes.LETTERING_WARN_FRAC:
        n += 1
        ladder.append(f"{n}) the words themselves are {round(pinfo['dialogue_need'] * 100)}% of the "
                      "room: cut a line, or shorten the longest one")
    n += 1
    ladder.append(f"{n}) this is two beats wearing one frame - give it to page_layout as two panels")
    return [lead + " In order of what they cost:"] + ladder


def _lettering_redraw(pw: float, ph: float, probe: dict) -> dict | None:
    """The request to send back to the illustrator when the drawing, not the lettering, is the problem.

    Lettering gets two rules - never cover a face, never obscure a word - and one freedom: shapes may
    hang off the frame and be clipped. When every arrangement allowed by that still breaks a rule, the
    page cannot be fixed by moving bubbles. What has to change is where the figures are, so the panel
    asks for a second take: same scene, slightly different pose, composition opened up where the words
    need to sit. It is written into the panel so the next agent can see and clear it.
    """
    wanted = probe.get("wanted") or []
    if not probe.get("blocked") or not wanted:
        return None
    zones, need = [], 0.0
    union = fitz.Rect(wanted[0])
    for r in wanted:
        need += r.get_area()
        union |= r
        zones.append(fitz.Rect(r))
    merged = True
    while merged:  # one instruction per patch of page, not one per bubble
        merged = False
        for i in range(len(zones)):
            for j in range(i + 1, len(zones)):
                shared = (zones[i] & zones[j]).get_area()
                if shared > 0.4 * min(zones[i].get_area(), zones[j].get_area()):
                    zones[i] |= zones[j]
                    del zones[j]
                    merged = True
                    break
            if merged:
                break
    pct_zones = [[round(z.x0 / pw * 100), round(z.y0 / ph * 100),
                  round(z.x1 / pw * 100), round(z.y1 / ph * 100)] for z in zones]
    dx = (union.x0 + union.x1) / 2 / pw - 0.5
    dy = (union.y0 + union.y1) / 2 / ph - 0.5
    # The figures go where the words are not: lettering wants the top, so the heads go low.
    vert = "upper" if dy > 0.1 else "lower" if dy < -0.1 else "middle"
    horiz = "right" if dx > 0.1 else "left" if dx < -0.1 else "centre"
    where = f"{vert} {horiz}" if not (vert == "middle" and horiz == "centre") else "centre"
    return {
        "reason": f"the lettering wants {round(need / (pw * ph) * 100)}% of this panel, and every "
                  f"arrangement either covers a face or hides a word",
        "quiet_zones_pct": pct_zones,
        "ask": f"second take at the same recommended_px - same scene, costumes, lighting and moment, "
               f"a slightly different pose with the figures toward the {where}, leaving the listed "
               f"zones as plain, uncluttered background (wall, fog, shadow, empty floor)",
    }


def _lettering_split(frac: float, limit: float, lettered: list, needs: list,
                     by_words: tuple | None = None) -> dict:
    """The request for a panel whose speech bubbles take up most of it: it needs a panel of its own.

    Bubbles over half the page is not a lettering problem any more, however clean the placement - the
    drawing has become wallpaper for a conversation. Real comics never let that happen: the writer
    hands the rest of the exchange to the next panel, which is also better storytelling - one image,
    one idea, one bubble. This names how many panels the words are really worth and which lines stay
    here, so the fix is an edit of the script rather than another game of bubble musical chairs.
    """
    lines = [" ".join(str(e.get("text", "")).split()) for e in lettered
             if str(e.get("style")) in DIALOGUE_STYLES]
    keep, move, run = [], [], 0.0
    for i, ln in enumerate(lines):
        cost = needs[i] if i < len(needs) else 0.0
        if keep and run + cost > limit:  # this panel is full: everything else goes on to the next
            move.append(ln)
        else:
            keep.append(ln)
            run += cost
    worth = max(2, math.ceil(frac / limit))
    reason = (f"speech bubbles take up {round(frac * 100)}% of the room this panel has for words, over "
              f"the {round(limit * 100)}% ceiling")
    if by_words:
        # Area says whether words FIT; the rules' word counts say whether they should have been written.
        # A small panel can hold 6 short bubbles in 15% of its area and still read as a wall of type, so
        # when the words are what crossed the line, the split is balanced by words and said in words.
        soft, hard = by_words
        total = sum(shapes.word_count(ln) for ln in lines)
        keep, move, run = [], [], 0
        for ln in lines:
            n = shapes.word_count(ln)
            if keep and run + n > soft:
                move.append(ln)
            else:
                keep.append(ln)
                run += n
        worth = max(2, math.ceil(total / soft))
        reason = (f"{total} words in one panel, over the {hard} the rules allow "
                  f"(comic_rules.txt §4: 50-75 words a panel)")
    if len(lines) < 2:
        ask = ("one line cannot be said in one panel at this length: cut it roughly in half, or hold "
               "the image a beat longer and let the second half land in the following panel")
    else:
        ask = (f"these words are worth {worth} panels, not one: keep this panel's share below and give "
               "each remaining line its own panel after it - its own framing of the same moment, "
               "reacting rather than repeating - then re-plan the page with the extra panels")
    return {"reason": reason, "lettering_frac": round(frac, 3), "limit": limit,
            "panels_needed": worth, "keep": keep, "move": move, "ask": ask}


@tool
def render_comic_page(
    page_num: int,
    manifest_path: str = "comic_manifest.json",
    font_path: str = HOUSE_FONT,
    custom_script_path: str = "",
) -> str:
    """
    Assembles a comic page from finished panels and writes it to vector PDF plus a 150 DPI PNG preview.

    Each panel is placed from its own PDF (`pages/page_XX_panel_YY.pdf`, built by
    `render_comic_panel`), scaled from its working size into its `pdf_rect`. This tool draws nothing of
    a panel itself: by the time a page is assembled, every panel - its art, its dialogue, its narrator
    boxes, its sound effects - is supposed to be finished and looked at. A panel with no PDF, or whose
    PDF predates an edit to its artwork or lettering, is named so you can finish that panel and render
    again; the sheet is never re-lettered as a whole.

    Only page-level furniture is drawn here: `page_elements`, at 0-100% of the page - mastheads, page
    numbers, cover type, a bleed of colour across the gutter. Frames are stroked after each panel is
    placed so the border covers the trimmed edge. Editing `pdf_rect` repositions a panel and its
    lettering together, because the lettering lives inside the panel.

    Where a shape actually landed is written back to each element as `placed_pct` - derived, read-only,
    for inspection. Fix problems by editing the intent (`tail_tip_pct`, `direction`, `max_chars`,
    `font_size`, or `rect_pct`) and rendering again. Styles: 'speech', 'thought', 'whisper', 'shout',
    'caption', 'sfx', 'plain_text'. Also accepts legacy `bubbles`/`captions` arrays and an optional
    `custom_script_path` defining `draw_custom(page, page_data)`.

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

    # 1. Drop each finished panel into its box. A panel PDF carries its own artwork, its dialogue,
    #    narrator boxes and sound effects, and its own page box as the clip, so assembling a page is
    #    placing pages: no re-drawing, no re-lettering, and nothing to look at except the panels that
    #    are not finished yet. `pdf_rect` alone decides where a panel sits and how big it prints.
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
            warnings.append(f"Panel {pid}: {pdf} is stale - its artwork or its lettering changed after it "
                            f"was rendered. Re-run render_comic_panel(page_num={page_num}, "
                            f"panel_num={pid}); what follows shows the panel as it was rendered, not as "
                            "it is written now.")
        elif _silent(pinfo):
            # Words were written for this panel and never drawn on it. Nothing is wrong with the panel -
            # it is simply half finished, and a page of beautiful silent art is not a comic page.
            incomplete.append(str(pid))
            warnings.append(f"Panel {pid}: {_silent(pinfo)} Letter its panel with "
                            f"render_comic_panel(page_num={page_num}, panel_num={pid}) before assembling "
                            "this page.")
        with fitz.open(pdf) as sub:
            page.show_pdf_page(panel_rect, sub, 0)  # the panel's own page box is the clip
        if pinfo.get("border", True):
            page.draw_rect(panel_rect, color=(0, 0, 0), width=2.0)
        for flag in pinfo.get("qc_flags") or []:
            if any(w in str(flag).lower() for w in LETTERING_WORDS):
                # A flag is a debt the *drawing* owes. Write a lettering fix into it and the panel is
                # locked: the director routes flags to the illustrator, the illustrator cannot move a
                # tail, and nothing clears a flag by itself, so the page never becomes book-ready.
                warnings.append(f"Panel {pid}: flagged '{flag}' - that is a lettering fix, not a drawing "
                                f"problem, so it is yours to make in this page's element data "
                                f"(tail_tip_pct, rect_pct, font_size). Change it, re-render, then delete "
                                f"the flag: edit_manifest(\"pages.{page_num}.panels.{pid}.qc_flags\", "
                                "delete=True). Leaving it here sends it back to the illustrator forever.")
            else:
                warnings.append(f"Panel {pid}: still flagged - {flag}. The lettering can go on, but the "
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

    # 4. Optional escape hatch: run custom PyMuPDF drawing hook if provided
    script_to_run = custom_script_path or page_data.get("custom_script", "")
    if script_to_run and os.path.exists(script_to_run):
        ns = runpy.run_path(script_to_run)
        if "draw_custom" in ns and callable(ns["draw_custom"]):
            ns["draw_custom"](page, page_data)

    total_elements = sum(
        len(p.get("elements", [])) + len(p.get("bubbles", [])) + len(p.get("captions", []))
        for p in page_data["panels"].values()
        ) + len(page_data.get("page_elements", []))

    if total_elements == 0:
        return (
            f"Error: Page {page_num} has 0 speech bubbles, captions, or text elements in comic_manifest.json. "
            "You MUST run overlay_bubble_grid on each panel, inspect the grid PNGs, and populate `elements` "
            "with dialogue/captions before calling render_comic_page."
        )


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
    # What the pipeline already knows about lettering pages of this shape, printed where it gets read.
    status += discoveries_for("letterer", ["page", "assembly"] +
                              [t for q in page_data["panels"].values() for t in panel_tokens(q)])
    return status
