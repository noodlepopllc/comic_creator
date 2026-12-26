"""Where the bubbles go, worked out by adding up numbers instead of by looking at previews.

Lettering used to be placed by eye: the tool drew a coordinate grid over the panel, an agent read the
grid, wrote `rect_pct`, rendered, looked at the result and nudged. On a tight panel that loop is
expensive and unbounded - which is how one panel came to be rendered a dozen times, each render
answering a question arithmetic could have answered before the first one.

This is that arithmetic. Exactly like the grid an agent looks at, the panel becomes a 100x100 array -
one cell per per cent of the frame - but each cell holds **how much it would cost to put type there**,
and the values run the way a reader's eye values the picture:

    middle of a face     the dearest cell in the panel         W_HEAD
    rim of a head        a quarter of that, easing to nothing  W_FACE_EDGE -> 0
    a torso              drawing, not information              W_BODY
    background           whatever the pixels say it is         the ink map

A head's value falls away from its middle instead of stepping down at its box edge, because "never hide
a face" is not a wall: a rim clipping a jaw is ordinary comics and the middle of a face is the one place
it never is. A head turned away from the camera has no expression to protect, so it is priced as the
body beneath it - the same assumption the keep-out rules already make when they let a tail cross an
over-the-shoulder shot.

Given that field, a candidate bubble is one sum over it, and an integral image makes every sum four
lookups, so a whole search - every position, every way of breaking the same words, every shape against
every shape already placed - is a handful of vectorised array operations. The shapes come from the words
through the same `diamond_shape` the renderer uses, so many short lines make a narrow, tall bubble that
fits the gap between two heads, and its tapered top and bottom rows are scored for the width they
actually take, which is less than the box around them: lettered as a diamond, a bubble gives the panel
its horizontal space back.

Nothing here draws and nothing here makes the rules. The two rules the render judges by - no face
hidden, no shape over anyone's words - are the same `shapes.FACE_COVER_MAX` and `INSET` applied here, so
the planner cannot pass a panel the renderer would fail, and no score can ever buy its way past a face:
the rules are a mask, not a term.
"""

import math
import os
import os.path as osp

import fitz  # PyMuPDF
import numpy as np
from smolagents import tool

from . import comic_shapes as shapes
from .manifest_edit import _load, _save
from .render_comic_page import (INSET, TYPE_CEILING, _bold_sibling, _face_entry, art_ink,
                                panel_geometry, to_frame_pct)

FIELD = 100              # the frame as a 100x100 field: one cell per per cent of it
FACE_ALLOW = shapes.FACE_COVER_MAX

# ---- the terrain, per cell ---------------------------------------------------------------------------
# One scale, and the scale is what a reader would pay for: type wants to sit on the least information in
# the picture, and the picture's information runs sky < flat wall < drawn background < clothing < the
# rim of a head < the middle of a face. Only the two hard rules can stop a placement; everything here
# ranks what the rules allow, so all of it is finite and none of it can make a face cheap.
W_HEAD = 36.0            # dead centre of a face: the dearest cell a panel contains
W_FACE_EDGE = 10.0       # at the recorded head box, where the ramp lands
W_BACK_HEAD = 6.0        # a head turned away has no expression to lose: priced as a torso
W_BODY = 6.0             # clothing and anatomy: avoidable, never forbidden
W_INK = 26.0             # the pixels' own busyness: 0.0 flat wall, 1.0 packed with line
W_GRAZE = 8.0            # the band just outside a head, where the ramp has not quite died away
W_TOUCH = 6.0            # a rim crossing another shape, while both sets of words stay clear
W_EDGE = 1.5             # type crowding the frame edge, which reads as lettering out of room
GRAZE_BAND = 5.0         # how far outside a head box the ramp keeps falling, in cells
EDGE_BAND = 3.0
BODY_WIDTH = 2.4         # shoulders, as a multiple of head width

# ---- the search's smaller terms ----------------------------------------------------------------------
TAIL_LEN = 12.0          # per unit of tail length as a fraction of the panel diagonal: short tails first
TAIL_HEAD = 2.0          # a tail clipping the OUTSIDE of a head box: normal, and how the speaker is named
TAIL_SHAPE = 60.0        # a tail crossing another bubble's body: it will be drawn under it, but it is
                         # still a tail threading through someone else's shape
TAIL_BODY = 1.0          # a tail crossing a torso or a turned head: ordinary, so nearly free
# A tail is not a scoring opportunity. Its whole job is to say who is speaking, so it is anchored to the
# speaker's head by construction and one thing about it is a rule rather than a price: it may cross the
# edge of a head - that is what pointing at one looks like from a bubble - but it may never cross the
# middle of one, because a tail through the middle of a face hides the face that is speaking.
CORE_BLOCK = 1e6         # the tail's path through the middle of a face: forbidden, not expensive
CORE_FRAC = 0.46         # how big that middle is, as a fraction of the head box
ORDER_BACK = 60.0        # a bubble above the line before it, which breaks the reading order
ORDER_SLACK = 2.0        # how far above it may sit without that counting as going backwards
SIDE_BONUS = 6.0         # a bubble on its speaker's own side of the frame
DIR_PENALTY = 60.0       # a bubble on the wrong side of its speaker's mouth
TYPE_TIE_CELLS = 6.0       # cells of the panel's quietest ground two placements can differ by before
                           # the bigger type stops being the reason to prefer one
MAX_ELEMENT_AREA = 0.45    # no one shape may cover this much of a panel, however free the ground


def _cells(rect) -> tuple:
    """A rect in frame per cent as the cells it covers: the field is one cell per per cent."""
    x0 = max(0, min(FIELD - 1, int(rect.x0)))
    y0 = max(0, min(FIELD - 1, int(rect.y0)))
    x1 = max(x0 + 1, min(FIELD, int(math.ceil(rect.x1))))
    y1 = max(y0 + 1, min(FIELD, int(math.ceil(rect.y1))))
    return x0, y0, x1, y1


def _integral(values: np.ndarray) -> np.ndarray:
    p = np.zeros((values.shape[0] + 1, values.shape[1] + 1), dtype=np.float64)
    p[1:, 1:] = np.cumsum(np.cumsum(values, axis=0), axis=1)
    return p


def _mask(rect) -> np.ndarray:
    m = np.zeros((FIELD, FIELD), dtype=np.float64)
    if rect is None or rect.get_area() <= 0:
        return m
    x0, y0, x1, y1 = _cells(rect)
    m[y0:y1, x0:x1] = 1.0
    return m


def _sums(prefix: np.ndarray, rect) -> float:
    """What one rect costs: four lookups into its integral image."""
    if rect is None or rect.get_area() <= 0:
        return 0.0
    x0, y0, x1, y1 = _cells(rect)
    return float(prefix[y1, x1] - prefix[y0, x1] - prefix[y1, x0] + prefix[y0, x0])


def _grid(prefix: np.ndarray, w: int, h: int, offs=None) -> np.ndarray:
    """The same rect at EVERY integer position at once: the whole search in one vectorised lookup.

    `offs` is a rect inside the box - one row of a bubble's silhouette - so the call scores the shape's
    real footprint rather than the rectangle around it. Left out, it is the whole box, and getting that
    default right matters more than anything else here: the four prefix reads cancel each other out if
    the offsets are all zero, which returns zero at every position and silently turns both hard rules -
    no bubble over another's words, no bubble over a face - into no-ops that report a clean panel.
    """
    ox0, oy0, ox1, oy1 = (0, 0, w, h) if offs is None else offs
    i = np.arange(FIELD - h + 1)[:, None]
    j = np.arange(FIELD - w + 1)[None, :]
    return (prefix[i + oy1, j + ox1] - prefix[i + oy0, j + ox1]
            - prefix[i + oy1, j + ox0] + prefix[i + oy0, j + ox0])


def _head_ramp(face) -> np.ndarray:
    """What one head costs: `W_HEAD` at its middle, `W_FACE_EDGE` at its box, nothing beyond the band.

    Measured across the box rather than in absolute units, so a head in profile - wide and flat - keeps
    the same middle-to-rim shape as one seen straight on. Outside the box the value falls to zero across
    GRAZE_BAND, which is what pulls a bubble to the quiet side of a head instead of pushing it into the
    far corner of the panel.
    """
    fx = ((np.arange(FIELD) + 0.5) - face.x0) / max(face.width, 1e-6)
    fy = ((np.arange(FIELD) + 0.5) - face.y0) / max(face.height, 1e-6)
    r = np.sqrt(fx[:, None] ** 2 + fy[None, :] ** 2)      # 0 at the middle, 1 at the box, >1 outside
    inside = W_FACE_EDGE + (W_HEAD - W_FACE_EDGE) * np.clip(1.0 - r, 0.0, 1.0) ** 1.25
    outside = W_GRAZE * np.clip(1.0 - (r - 1.0) / GRAZE_BAND, 0.0, 1.0) ** 2
    return np.where(r <= 1.0, inside, outside)


def head_boxes(panel: dict, to_frame=None) -> tuple:
    """A panel's heads as two lists of frame-per-cent rects: readable faces, and heads turned away.

    The keep-out rules keep only the first, because they are about a face. The terrain needs both - a
    head seen from behind is still a figure in the drawing, it is just not information a reader is
    trying to keep - so the `back` flag is read here instead of being discarded on the way in.
    """
    boxes = panel.get("face_boxes") or []
    if isinstance(boxes, (list, tuple)) and len(boxes) == 4 and all(
            isinstance(v, (int, float)) for v in boxes):
        boxes = [boxes]
    visible, turned = [], []
    for b in boxes:
        entry = _face_entry(b)
        if entry is None:
            continue
        x0, y0, x1, y1 = entry[:4]
        if to_frame is not None:      # heads are recorded against the drawing, not the frame window
            x0, y0, x1, y1 = to_frame_pct(to_frame, [x0, y0, x1, y1])[:4]
        (turned if "back" in entry[4:] else visible).append(fitz.Rect(x0, y0, x1, y1))
    return visible, turned


def body_of(head) -> fitz.Rect:
    """The figure a head sits on, in frame per cent: derived, because the illustrator records heads.

    Shoulders are taken wider than the head and the figure runs to the bottom of the frame, because
    below the chin there is nothing but the figure until the panel ends.
    """
    w = max(head.width * BODY_WIDTH, 8.0)
    cx = (head.x0 + head.x1) / 2.0
    top = max(head.y1 - head.height * 0.1, 0.0)
    return fitz.Rect(max(0.0, cx - w / 2.0), min(top, 99.0), min(cx + w / 2.0, 100.0), float(FIELD))


def mouth_of(face) -> list:
    """Where a tail has to end for this head to be the speaker: at the chin, not in the eye."""
    return [(face.x0 + face.x1) / 2.0, face.y1 - face.height * 0.12]


def face_core(face, frac: float = CORE_FRAC) -> fitz.Rect:
    """The middle of a head: the part a tail may never cross.

    The rule is not "stay off the head box". A tail that clips a jawline or runs along a cheek is how a
    speaker is named, and holding tails a box-width away would give a page a field of long thin arrows.
    What a tail may not do is cut through the middle of somebody's face, because that face is the thing
    the reader is trying to read. So the head box is split in two: its outside is fair game and this
    rectangle, the middle of it, is as forbidden as another bubble's words.
    """
    cx, cy = shapes.head_of(face)
    return fitz.Rect(cx - face.width * frac / 2.0, cy - face.height * frac / 2.0,
                     cx + face.width * frac / 2.0, cy + face.height * frac / 2.0)


def tip_variants(face) -> list:
    """The points a tail may end at on this head: its edge, at chin height, never its middle.

    Anchoring the tip to the head is what makes the speaker obvious without any scoring, and it is the
    same test the render applies afterwards - a tail near a head and pointing at it. The jaw on the
    bubble's own side reads best, so both sides are offered and the search takes whichever one its box
    lands on; the chin is there for a bubble sitting directly below, which is where a tail points
    straight up the middle of the face and the face is never crossed.
    """
    chin = face.y1 - face.height * 0.14
    return [(face.x0, chin),                      # the jaw nearest a bubble on the left
            (face.x1, chin),                      # the jaw nearest a bubble on the right
            ((face.x0 + face.x1) / 2.0, face.y1)]  # the chin, for a bubble directly below


class Field:
    """The panel as terrain, plus the integral images that make any box one lookup.

    `hard` is where type may not go at all - another shape's words - and the face rule is applied
    separately and exactly as the renderer applies it. Everything else is `soft`. A candidate is legal
    or it is discarded; among the legal ones the numbers choose.
    """

    def __init__(self, visible: list, turned: list = (), ink=None):
        self.soft = np.zeros((FIELD, FIELD), dtype=np.float64)
        self.hard = np.zeros((FIELD, FIELD), dtype=np.float64)
        self.visible = list(visible)
        self.turned = list(turned)
        self.bodies = [body_of(h) for h in self.visible + self.turned]
        self.face_grids = [(f, _integral(_mask(f))) for f in self.visible]
        self._face_solid = np.zeros((FIELD, FIELD), dtype=np.float64)
        self._body_solid = np.zeros((FIELD, FIELD), dtype=np.float64)
        self._shape_solid = np.zeros((FIELD, FIELD), dtype=np.float64)
        self._core_solid = np.zeros((FIELD, FIELD), dtype=np.float64)
        for f in self.visible:
            self._face_solid += _mask(f)
            self._core_solid += _mask(face_core(f))
        for b in self.bodies:
            self._body_solid += _mask(b)
        for f in self.turned:
            self._body_solid += _mask(f)
        if ink:
            self.add_art(ink)

    # ---- terrain layers ------------------------------------------------------------------------------
    def _changed(self):
        """Say that the field moved. Its running totals are cached, and a stale total is worse than no
        total: the next shape would be scored against the panel as it was before the last bubble went in.
        """
        self._built = False

    def add_art(self, ink):
        """The pixels' say: the busyness grid stretched over the field. A flat wall is nearly free."""
        g = np.array([[float(v) for v in row] for row in ink], dtype=np.float64)
        ys = (np.arange(FIELD) * g.shape[0] / FIELD).astype(int)
        xs = (np.arange(FIELD) * g.shape[1] / FIELD).astype(int)
        self.soft += W_INK * g[np.ix_(ys, xs)]
        self._changed()

    def add_heads(self):
        for f in self.visible:
            self.soft += _head_ramp(f)
        for f in self.turned:
            self.soft += W_BACK_HEAD * _mask(f)
        for b in self.bodies:
            self.soft += W_BODY * _mask(b)
        self._changed()

    def add_edges(self):
        band = np.zeros((FIELD, FIELD), dtype=np.float64)
        n = int(EDGE_BAND)
        band[:n, :], band[-n:, :], band[:, :n], band[:, -n:] = 1.0, 1.0, 1.0, 1.0
        self.soft += W_EDGE * band
        self._changed()

    def add_occupied(self, box, words):
        """Say where a placed shape went, so the next line's search sees it."""
        self.soft += W_TOUCH * _mask(box)
        self._shape_solid += _mask(box)
        if words is not None:
            self.hard += _mask(words)
        self._changed()

    # ---- judging a box -------------------------------------------------------------------------------
    def build(self):
        if not getattr(self, "_built", False):
            self._softp = _integral(self.soft)
            self._hardp = _integral((self.hard > 0).astype(np.float64))
            self._shapep = _integral((self._shape_solid > 0).astype(np.float64))
            self._built = True
        return self

    def cost(self, rect, rows=None) -> float:
        self.build()
        if not rows:
            return _sums(self._softp, rect)
        total = 0.0
        for (fx0, fy0, fx1, fy1, wt), (x, y, w, h) in rows:
            total += wt * _sums(self._softp,
                                fitz.Rect(x + fx0 * w, y + fy0 * h, x + fx1 * w, y + fy1 * h))
        return total

    def face_overlap(self, rect) -> float:
        """Worst fraction of any readable face this box sits on - the renderer's own rule."""
        worst = 0.0
        for face, pre in self.face_grids:
            worst = max(worst, _sums(pre, rect) / max(face.width * face.height, 1e-9))
        return worst

    def legal(self, rect) -> bool:
        self.build()
        return _sums(self._hardp, rect) == 0.0

    def quiet_cell(self) -> float:
        """What one cell of this panel's quietest ground costs, used to compare two scores honestly."""
        self.build()
        return float(np.percentile(self.soft, 20))


# ---- the shapes being placed ------------------------------------------------------------------------
# How much of the frame's width to try the copy across, widest first. This is the shape dial, and it is
# the only one lettering really has: a sentence does not have to live on one line, so the same words can
# be a wide short bar or a narrow tall column, and which one the panel gets is what the search decides.
# The rungs are close together on purpose - the difference between a bubble that clears a shoulder and
# one that does not is a few per cent of width.
WIDTH_LADDER = tuple(round(0.78 * 0.82 ** i, 3) for i in range(11))
# How tall a bubble may get before it stops being a bubble. Twelve lines is a paragraph with a tail on
# it, so the search stops there and the report says to split the line rather than printing a column.
MAX_LINES = 8
LINE_PENALTY = 3.0     # each line past the third: a shape that reads well beats one that merely fits
FIT_SLACK = 0.5        # points of room left in a box, so the render's fit test never has to be rounded up


def _up(pct: float) -> float:
    """A box size the page can actually name: percentages go to one decimal, so round up to one."""
    return math.ceil(pct * 10.0 - 1e-9) / 10.0


def _setting(rows: list, size: float, box_w: float, ix: float, iy: float, pw: float, ph: float,
             font, font_name: str) -> dict | None:
    """A bubble's box and its row map, from the rows of type it will really hold.

    The rows are the bubble, not the box around them. A diamond's first and last rows are short, so they
    cannot cover what its middle rows cover, and pricing the rows one at a time is what stops the search
    treating every shape as a rectangle - which is why the same words can afford a narrow column between
    two heads and could not afford the box that column is drawn inside.

    The box is then rounded up to the nearest tenth of a per cent, which is the smallest box `rect_pct`
    can name, and a hair of room is left in its height. Both halves of that matter for the same reason:
    the render measures its words against `width x (1 - 2 inset) - 2 pt` inside the box it is handed, and
    grows any box that comes up short. Since a diamond's line breaks really do turn on half a point, a
    plan measured on a box the page cannot name is a plan the page will quietly redraw.
    """
    widths = [shapes.text_width(r, size, font, font_name) for r in rows] or [0.0]
    need = shapes.text_block_height(size, len(rows), font, font_name)
    if max(widths) > box_w * (1.0 - 2 * ix):
        return None     # a row wider than the box's own type space is a shape that does not exist
    box_h = max(need + FIT_SLACK, 8.0) / max(1.0 - 2 * iy, 0.2)
    # Both sides go UP to the nearest tenth of a per cent, which is the smallest box `rect_pct` can
    # name. A box the page reads a hair smaller than the one that was measured is a box whose words get
    # re-broken, and a diamond's line breaks really do turn over half a point.
    wp, hp = _up(box_w / pw * 100.0), _up(box_h / ph * 100.0)
    box_w, box_h = wp * pw / 100.0, hp * ph / 100.0
    if box_w > pw * 0.98 or box_h > ph * 0.98 or len(rows) > MAX_LINES:
        return None
    first, nxt = shapes.line_metrics(font, font_name)
    lo, row_fr = iy, []
    for i, wd in enumerate(widths):
        hi = (iy * box_h + size * (first + nxt * i)) / box_h
        # The rounded corners fill part of the first and last rows and little of the middle, so the
        # taper is discounted rather than the whole box being trusted.
        wt = 0.75 if i in (0, len(rows) - 1) and len(rows) > 2 else 1.0
        row_fr.append((ix, lo, ix + wd / box_w, hi, wt))
        lo = hi
    return {"size": round(size, 2), "n": len(rows), "lines": rows, "box": (wp, hp), "rows": row_fr,
            "area": (wp / 100.0) * (hp / 100.0), "extra": LINE_PENALTY * max(0, len(rows) - 3)}


def type_ceiling(style: str, asked: float | None) -> float:
    """The size these words will be set at, which is not necessarily the size they were asked for.

    Reading type has one house size and it is a ceiling, and the render clamps to it without comment.
    Planning at an authored 9 pt and printing at 7.5 pt is how a plan that measured perfectly still gets
    reflowed, so the planner clamps here too and every shape it offers is a shape at the size the page
    will actually use.
    """
    reading = style in shapes.READING_STYLES
    want = float(asked) if asked else (TYPE_CEILING if reading else 9.0)
    return min(want, TYPE_CEILING) if reading else want


def bubble_settings(text: str, font, font_name: str, pw: float, ph: float, style: str = "speech",
                    ceiling: float = TYPE_CEILING, caps: bool = True) -> list:
    """Every shape these words can be lettered into, at the size the renderer itself would use.

    One width at a time: the width is chosen and `pack_text` - the renderer's own fitter - is asked what
    breaks and what size that width produces, with the same box, the same ceiling and the same floor the
    render will use. Asking the question the renderer will answer is the whole point. A shape the planner
    can afford is a box the page fills the same way, so the score is the printed panel and not an
    estimate of it, and "the authored box needed N pt more height" only ever means a person pinned a box
    the words were never measured in.

    The copy is flowed freely. A sentence does not have to stay on its line and neither does a clause -
    the breaks are where the shape comes from - so the same words can be a wide two-line bar or a narrow
    six-line column and the panel decides which it gets. Line breaks the author set by hand are not
    thrown away: wherever a box is wide enough to hold them, the render keeps them, so at that width the
    planner asks the same question with the same source and gets the same answer, which is the intended
    reading offered as one shape among the others. It wins only if the numbers say so.
    """
    ix, iy = shapes.TEXT_INSET.get(style, (0.12, 0.12))
    diamond = style in shapes.DIAMOND_STYLES
    # Measure the glyphs that will really be drawn. Half the book's lettering is set in caps from
    # lowercase in the manifest, and lowercase is narrower - a plan sized on lowercase is a box the
    # render has to grow.
    caps = caps and style in shapes.UPCASED_STYLES  # an element may still ask for its own casing
    up = (lambda s: s.upper()) if caps else (lambda s: s)
    flat = " ".join(up(str(text)).split())
    size = type_ceiling(style, ceiling)
    authored = [up(ln.strip()) for ln in str(text).splitlines() if ln.strip()] or [flat]
    out, seen = [], set()
    for frac in WIDTH_LADDER:
        # The box is what is chosen, and it is chosen in the units the page can name: a width rounded up
        # to a tenth of a per cent, so the shaping below happens at the width the render will read back.
        wp = _up(frac * 100.0)
        box_w = wp * pw / 100.0
        # What the render will measure its words against, to the point: the shape's inset as a fraction
        # of the box, and 2 pt off the width for the way a textbox is set inside it.
        inner_w = box_w * (1.0 - 2 * ix) - 2.0
        if inner_w < 24.0:
            continue
        widest = max((shapes.text_width(ln, size, font, font_name) for ln in authored), default=0.0)
        # Breaks the box can hold are kept; breaks it cannot are dropped and the words are flowed, which
        # is exactly what the render does, and why a planned box never comes back re-broken.
        src = ("\n".join(authored) if widest <= inner_w else flat)
        # The first pass has no height limit, so at the house size narrower simply means more lines.
        got, wrapped = shapes.pack_text(src, inner_w, ph * 0.9, font, font_name, size,
                                        shapes.MIN_FONT, None, "diamond" if diamond else "block")
        st = _setting((wrapped or "").splitlines() or [flat], got, box_w, ix, iy, pw, ph,
                      font, font_name)
        if not st:
            continue
        # The second pass is the one that counts. It asks the same fitter the same question with the
        # height this box really has, which is the only question the render will ask: a box the words
        # overflow gets its type stepped down and its shape stretched, and a plan that priced the
        # unlimited-height answer would be scoring a bubble that never gets printed. What comes back is
        # the shape the page shows, so it is what gets scored.
        box_h = st["box"][1] * ph / 100.0
        again, wrapped2 = shapes.pack_text(src, inner_w, max(box_h * (1.0 - 2 * iy), 8.0), font,
                                           font_name, size, shapes.MIN_FONT, None,
                                           "diamond" if diamond else "block")
        st2 = _setting((wrapped2 or "").splitlines() or [flat], again, box_w, ix, iy, pw, ph,
                       font, font_name)
        if st2:
            st = st2
        key = (st["size"], st["n"], round(st["box"][0], 1), round(st["box"][1], 1))
        if key not in seen:
            seen.add(key)
            out.append(st)
    out.sort(key=lambda s: (-s["size"], s["area"]))
    return out


# ---- the search -------------------------------------------------------------------------------------
def tail_path(rect: fitz.Rect, tip: list, steps: int = 20) -> list:
    """Points along the tail, from the bubble's rim to the mouth.

    The body is already scored, so the tail starts where the shape ends. It is the line a reader
    follows, and what it crosses is half of whether a placement works.
    """
    cx, cy = (rect.x0 + rect.x1) / 2.0, (rect.y0 + rect.y1) / 2.0
    dx, dy = tip[0] - cx, tip[1] - cy
    t0 = 0.5 / max(abs(dx), abs(dy), 1e-6)          # leave the body, start at the rim
    ts = (t0 + (1.0 - t0) * i / (steps - 1) for i in range(steps))
    return [(cx + dx * t, cy + dy * t) for t in ts]


def place_one(setting: dict, field: Field, tips: list, *, side: str = "", direction: str = "",
              order_from: tuple | None = None, pw: float = 1.0, ph: float = 1.0) -> dict | None:
    """The best box for one bubble, over the whole frame, in one pass.

    Every legal position of this silhouette is scored at once: the field is summed over the shape's own
    rows, the face rule is applied as a mask and not a price, and the tail is drawn from each position
    to each anchor the speaker's head offers. The winner comes back with its score, so a placement is
    reviewable as a number instead of a taste.

    `tips` are head-edge anchors from `tip_variants`, never the middle of a head. Which end of a tail
    lands where is not something the score gets to trade away - it is how the panel says who is
    speaking - so a box whose only tail would cut through the middle of a face is discarded, not priced.
    """
    wp, hp = setting["box"]        # percentages of the frame, the same space the field and the score live in
    # Rounded UP to cells: a box that is 52.4 cells wide occupies 53 of them, and a position search that
    # assumed 52 would let it start one cell too late and print its last column past the frame's edge.
    w, h = math.ceil(wp), math.ceil(hp)
    if w >= FIELD or h >= FIELD:
        return None
    field.build()
    ok = _grid(field._hardp, w, h) == 0.0
    for face, pre in field.face_grids:
        # The rule the render applies, vectorised: covering more of a face than the allowance is not
        # expensive, it is out.
        ok &= _grid(pre, w, h) / max(face.width * face.height, 1.0) <= FACE_ALLOW

    # The silhouette, not the box: each row of type scored across the width that row really takes.
    if len(setting["rows"]) > 1:
        soft = np.zeros((FIELD - h + 1, FIELD - w + 1), dtype=np.float64)
        for fx0, fy0, fx1, fy1, wt in setting["rows"]:
            offs = (int(np.clip(fx0 * w, 0, w - 1)), int(np.clip(fy0 * h, 0, h - 1)),
                    int(np.clip(fx1 * w, 1, w)), int(np.clip(fy1 * h, 1, h)))
            soft += wt * _grid(field._softp, w, h, offs)
    else:
        soft = _grid(field._softp, w, h)

    xs = np.arange(FIELD - w + 1)[None, :] + w / 2.0     # each candidate's centre, for tail and order
    ys = np.arange(FIELD - h + 1)[:, None] + h / 2.0
    order = np.where(ys < (order_from[1] - ORDER_SLACK), ORDER_BACK, 0.0) if order_from \
        else np.zeros((FIELD - h + 1, FIELD - w + 1), dtype=np.float64)
    diag = math.hypot(FIELD, FIELD)
    steps = 8
    prefer = side if side in ("left", "right") else ""
    best = None
    # One pass per anchor on the speaker's head. Whichever anchor the box lands nearest owns the tail,
    # and a box that can only reach a mouth by cutting through the middle of the face is dropped rather
    # than priced, so who is speaking is never a matter of taste.
    for tip in [list(t) for t in tips]:
        dx, dy = tip[0] - xs, tip[1] - ys
        cost = soft + order + TAIL_LEN * np.hypot(dx, dy) / diag
        cross = np.zeros((FIELD - h + 1, FIELD - w + 1), dtype=np.float64)
        for s in range(1, steps):
            t = s / steps
            px = np.clip((xs + dx * t).astype(int), 0, FIELD - 1)
            py = np.clip((ys + dy * t).astype(int), 0, FIELD - 1)
            core = field._core_solid[py, px] > 0
            cross += np.where(core, CORE_BLOCK, 0.0)
            # Clipping the OUTSIDE of a head box is how pointing at a head looks, so it is not punished.
            cross += np.where((field._face_solid[py, px] > 0) & ~core, TAIL_HEAD, 0.0)
            # Crossing another bubble's body is allowed: the renderer draws bottom-first, so the higher
            # box simply covers the part that would have shown. It is still cheaper not to thread one.
            cross += np.where(field._shape_solid[py, px] > 0, TAIL_SHAPE, 0.0)
            cross += np.where(field._body_solid[py, px] > 0, TAIL_BODY, 0.0)
        cost = cost + cross
        if prefer:
            cost += SIDE_BONUS * np.clip((xs - 50.0) / 50.0 if prefer == "left"
                                        else (50.0 - xs) / 50.0, 0, None)
        if direction:
            wrong = (ys < tip[1]) if direction.startswith("above") else (ys > tip[1])
            cost += np.where(wrong, DIR_PENALTY, 0.0)
        cost = np.where(ok & (cross < CORE_BLOCK), cost, np.inf)
        if not np.isfinite(cost).any():
            continue
        iy, ix = np.unravel_index(np.argmin(cost), cost.shape)
        if best is None or cost[iy, ix] < best["cost"]:
            best = {"cost": float(cost[iy, ix]), "rect": fitz.Rect(float(ix), float(iy), ix + wp,
                                                                  iy + hp),
                    "tip": [round(float(tip[0]), 1), round(float(tip[1]), 1)],
                    "n_lines": setting["n"], "font_size": setting["size"],
                    "lines": setting["lines"],
                    "width_pct": round(wp, 1), "height_pct": round(hp, 1),
                    "tail_len_pct": round(math.hypot(tip[0] - (ix + w / 2.0),
                                                     tip[1] - (iy + h / 2.0)) / diag * 100, 1)}
    return best


# ---- planning a panel -------------------------------------------------------------------------------
def speaker_faces(elements: list, faces: list) -> dict:
    """Which head belongs to which speaker, read off the panel rather than guessed.

    A panel that has been lettered before already says: a speaker's tail ends at their head, so the head
    nearest an existing tip is that speaker's. A panel that has never been lettered is matched by
    position - heads and speakers both read left to right, which is the same guess a reader makes from
    the drawing. Nobody gets two heads and two speakers never get one.
    """
    who = {}
    for el in elements:
        if not isinstance(el, dict) or not el.get("speaker") or not el.get("tail_tip_pct"):
            continue
        tip = el["tail_tip_pct"]
        if faces:
            near = min(range(len(faces)), key=lambda i: math.dist(tip, shapes.head_of(faces[i])))
            who[str(el["speaker"])] = faces[near]
    if who:
        return who
    order = list(dict.fromkeys(str(e.get("speaker") or "") for e in elements
                               if isinstance(e, dict) and e.get("speaker")))
    if not faces or not order:
        return {}
    left_to_right = sorted(faces, key=lambda f: (f.x0 + f.x1) / 2.0)
    if len(order) <= len(left_to_right):
        return dict(zip(order, left_to_right[:len(order)]))
    return {s: left_to_right[i % len(left_to_right)] for i, s in enumerate(order)}


def plan_panel(panel: dict, font, font_name: str, pw: float, ph: float, ink=None,
               geo=None, display=None) -> dict:
    """Place a whole panel's lettering in one pass and say what each choice cost.

    Elements are placed in the order the reader meets them - top of the panel first - and each one is
    written into the field before the next is searched, so a later bubble can never land in an earlier
    one's words. What used to be a render and a look happens once, as numbers.

    Placement order is reading order; the DRAW order is the opposite, bottom of the panel first, which
    is what keeps a low bubble's tail from being painted across a high bubble's box. That belongs to the
    renderer, which owns the page's layers; here it means a high bubble's words are never scored against
    a low bubble's tail.
    """
    visible, turned = head_boxes(panel, to_frame=geo)
    elements = [e for e in (panel.get("elements") or []) if isinstance(e, dict) and e.get("text")]
    if not elements:
        elements = [dict(e) for e in (panel.get("lines") or []) if isinstance(e, dict) and e.get("text")]
        for e in elements:
            e.setdefault("style", str(e.get("kind", "speech")))
    who = speaker_faces(elements, visible)
    # Reading order: the first bubble the reader meets is placed first, so everything after it knows
    # what has already been written and cannot be put above the line it is answering. A panel that has
    # never been lettered has no coordinates to sort by, and keeps the order it was written in.
    def _meets(e):
        box = e.get("rect_pct")
        anchor = box if box else (e.get("tail_tip_pct") or [0.0, 0.0])
        return (anchor[1], anchor[0])
    elements = sorted(elements, key=_meets)
    field = Field(visible, turned=turned, ink=ink)
    field.add_heads()
    field.add_edges()
    out, total, last = [], 0.0, None
    # Once a placement is this cheap, spending more cells to make the type bigger is not worth it;
    # below it, the more readable of two equally clear boxes wins.
    quiet = max(1.0, field.quiet_cell() * TYPE_TIE_CELLS)
    for i, el in enumerate(elements):
        style = str(el.get("style", el.get("kind", "speech")))
        if style == "narrator":   # the same box under another name, and the render draws it that way
            style = "caption"
        text = str(el.get("text", ""))
        ix, iy = INSET.get(style, (0.1, 0.12))
        # Every shape at the size and casing the page will use, so what the search prices is the printed
        # box. `max_chars` is deliberately not passed: an authored line length is ignored inside an
        # authored box, and the planner is only ever planning authored boxes.
        # Display lettering is drawn in the heavy companion face when the render can find one, and a wider
        # face is a wider box: measuring a shout in the body face plans a box its words will not fit in.
        if style in ("sfx", "shout") and display:
            e_font, e_name = shapes.get_font(display[1]), display[0]
        else:
            e_font, e_name = font, font_name
        settings = [s for s in bubble_settings(text, e_font, e_name, pw, ph, style,
                                              el.get("font_size"),
                                              str(el.get("case", "upper")) == "upper")
                    if s["area"] <= MAX_ELEMENT_AREA]
        face = who.get(str(el.get("speaker") or ""))
        # The tail is anchored to the speaker's head rather than scored: its edge, at chin height, on
        # whichever side the bubble lands. An authored `tail_tip_pct` still counts, but only as a say in
        # which side - it cannot pull the tip into the middle of somebody's face.
        tips = tip_variants(face) if face is not None else [list(el.get("tail_tip_pct") or [50.0, 45.0])]
        if el.get("tail_tip_pct") and face is not None:
            tips = [min(tips, key=lambda t: math.dist(t, el["tail_tip_pct"]))]
        best, best_key = None, None
        for setting in settings:
            cand = place_one(setting, field, tips, side=str(el.get("side", "")),
                             direction=str(el.get("direction", "")), order_from=last, pw=pw, ph=ph)
            if cand is None:
                continue
            cand["cost"] += setting["extra"]
            # Two placements within a few cells of the panel's quietest ground are equally clear, and of
            # those the bigger type wins; past that line, what the shape covers is what decides.
            key = (round(cand["cost"] / quiet), -cand["font_size"], cand["cost"])
            if best_key is None or key < best_key:
                best, best_key = cand, key
        if best is None:
            out.append({"index": i, "style": style, "text": text[:40], "placed": False,
                        "why": f"no shape of these words - any width down to {int(WIDTH_LADDER[-1] * 100)}%"
                               f" of the frame, up to {MAX_LINES} lines - keeps every face clear and every"
                               f" neighbour's words unwritten. Split the line into two bubbles, or shorten"
                               f" it: the panel has no room for this copy as one shape"})
            continue
        box = best["rect"]
        inner_box = fitz.Rect(box.x0 + box.width * ix, box.y0 + box.height * iy,
                              box.x1 - box.width * ix, box.y1 - box.height * iy)
        field.add_occupied(box, inner_box)
        last = ((box.x0 + box.x1) / 2.0, (box.y0 + box.y1) / 2.0)
        total += best["cost"]
        out.append({"index": i, "style": style, "text": text[:40], "placed": True,
                    "rect_pct": [round(v, 1) for v in (box.x0, box.y0, box.x1, box.y1)],
                    "tail_tip_pct": best["tip"], "score": round(best["cost"], 2),
                    "n_lines": best["n_lines"], "font_size": best["font_size"],
                    "lines": best["lines"],
                    "width_pct": best["width_pct"], "height_pct": best["height_pct"],
                    "tail_len_pct": best["tail_len_pct"],
                    "face_overlap": round(field.face_overlap(box), 3)})
    out.sort(key=lambda p: -(p.get("rect_pct") or [0, 100, 0, 100])[1])
    return {"placements": out, "total_score": round(total, 2), "faces": len(visible),
            "turned": len(turned), "unplaced": sum(1 for p in out if not p["placed"])}


# ---- the tool ---------------------------------------------------------------------------------------
@tool
def place_panel_text(page_num: int = 1, panel_num: int = 1,
                     manifest_path: str = "comic_manifest.json") -> str:
    """Works out where a panel's lettering goes by scoring the whole panel, and writes the answer into
    `elements`, so the next render is a check rather than an experiment.

    The panel becomes a 100x100 field of costs - the middle of a face the dearest cell there is, the rim
    of a head cheaper, a torso cheaper still, flat background almost free - and every candidate bubble
    is one sum over it. It uses the panel's own `face_boxes`, its own pixels and the words it was given,
    so it answers the questions a render answers without spending one. Bubbles are sized from the words
    in the house diamond, so many short lines make a narrow tall shape that fits between two heads and
    spends less width than a rectangle of the same words.

    Read the score table, then `render_comic_panel` ONCE. A score near 0 is a box on clear art with
    nothing near it. A score over ~40 means the panel is short of room, which is a layout question
    (`headroom_pct`, or the exchange wanting its own panel) and not a nudge.

    Args:
        page_num: Page number (0 = cover).
        panel_num: Which panel to place its lettering for.
        manifest_path: Path to comic_manifest.json.
    """
    if not os.path.exists(manifest_path):
        return f"Error: {manifest_path} not found."
    manifest = _load(manifest_path)
    page = (manifest.get("pages") or {}).get(str(page_num))
    if not page:
        return f"Error: Page {page_num} not found in manifest."
    panel = (page.get("panels") or {}).get(str(panel_num))
    if not panel:
        return f"Error: Panel {panel_num} not found on page {page_num}."
    px0, py0, px1, py1 = panel["pdf_rect"]
    final = fitz.Rect(px0, py0, px1, py1)
    geo = panel_geometry(panel, final)
    crop = geo["crop"]
    # Lettering is composed in FINAL points - `render_comic_panel` draws it on a page the size the panel
    # prints at and nests that into the frame - so the numbers a shape is measured against are print
    # points, not art pixels. Percentages survive that scaling and points do not: a 2 pt inset and a
    # 7.5 pt line of type take up four times as much of a panel that prints 135 pt wide as of a drawing
    # that is 496 px wide. Planning against the drawing is how every box comes out too small to hold its
    # own words, which is the single most expensive mistake a planner can make.
    pw, ph = geo["final"].width, geo["final"].height
    # The house face, because that is what the render uses: it never reads the panel's `font_path`.
    font = shapes.get_font(shapes.HOUSE_FONT if osp.exists(shapes.HOUSE_FONT) else None)
    font_name = "comic" if osp.exists(shapes.HOUSE_FONT) else "helv"
    display = _bold_sibling(shapes.HOUSE_FONT if osp.exists(shapes.HOUSE_FONT) else None)
    ink = art_ink(str(panel.get("final_image") or ""), crop)
    result = plan_panel(panel, font, font_name, pw, ph, ink=ink, geo=geo, display=display)

    els = [e for e in (panel.get("elements") or []) if isinstance(e, dict)]
    if not els:
        els = [{"style": str(l.get("kind", "speech")), "text": l.get("text", ""),
                "speaker": l.get("speaker")} for l in (panel.get("lines") or [])
               if isinstance(l, dict) and l.get("text")]
    for place in result["placements"]:
        if not place["placed"]:
            continue
        el = els[place["index"]]
        el["style"] = el.get("style") or place["style"]
        el["rect_pct"] = place["rect_pct"]
        el["tail_tip_pct"] = place["tail_tip_pct"]
        el["font_size"] = place["font_size"]
        el["plan"] = {"score": place["score"], "lines": place["n_lines"],
                      "line_breaks": place["lines"],
                      "shape_pct": [place["width_pct"], place["height_pct"]],
                      "tail_len_pct": place["tail_len_pct"]}
    panel["elements"] = els
    panel["placement_score"] = result["total_score"]
    _save(manifest_path, manifest)

    lines = [f"PLACED {len(result['placements'])} element(s) on page {page_num} panel {panel_num}: "
             f"frame {pw:.0f}x{ph:.0f} pt, {result['faces']} face(s) kept clear"
             + (f", {result['turned']} turned away and priced as bodies" if result["turned"] else "")
             + f". Total score {result['total_score']}. Render this panel ONCE - every box here was "
             "summed against the panel, not eyeballed."]
    for p in result["placements"]:
        if not p["placed"]:
            lines.append(f"  {p['text']!r} NOT PLACED: {p['why']}")
            continue
        lines.append(f"  {p['style']} {p['rect_pct']} tail {p['tail_tip_pct']} - score {p['score']}, "
                     f"{p['n_lines']} lines at {p['font_size']:g} pt, "
                     f"{p['width_pct']}x{p['height_pct']}% of the frame, tail {p['tail_len_pct']}%, "
                     f"face overlap {p['face_overlap']}")
    lines.append("Drawn bottom-first by the renderer, so a lower bubble's tail cannot cross a higher "
                 "bubble's box.")
    if result["unplaced"]:
        lines.append(f"{result['unplaced']} element(s) could not be placed legally. That is a layout "
                     "problem: the panel needs more clear air (frame_win_pct, or its fallback_px) or "
                     "the exchange needs its own panel. Nudging cannot create the room.")
    return "\n".join(lines)
