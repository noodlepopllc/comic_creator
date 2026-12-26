"""Vector drawing primitives for comic lettering: bubbles that size themselves to their
words, tails that can never point inside their own bubble, collision-free placement,
thought clouds, starbursts and curved sound-effect lettering.

Pure presentation code - every function takes PDF-point geometry and draws. All decisions the
lettering agent makes stay in comic_manifest.json; this module only knows how to draw them.
"""

import itertools
import math

import fitz

# MuPDF reserves vertical room per line: the first line wants (ascender - 2 x descender) x fontsize
# and each later line (ascender - descender) x fontsize, which for the house Comic face measures out
# to 1.685 and 1.394. Those two numbers are what `text_block_height` falls back to for a font MuPDF
# reports no metrics for; every real face is measured from the font itself, because a face like
# Impact needs 1.431 and 1.220 and sizing it as Comic makes every box a fifth too tall.
_FIRST_LINE = 1.685
_NEXT_LINE = 1.394

# The face the book is lettered in: bold, not regular. At the size a speech bubble is set at, regular
# Comic Sans loses its stems and reads grey - and once the page is photographed and compressed, it goes
# anorexic. The heavy face is about four per cent wider and exactly as tall as its regular sibling, so
# no bubble changes shape and no measurement elsewhere has to move; the type just becomes readable.
# Every tool takes the default from here, so the page is never set in a different face from the one the
# planner measured the words in. An element's own `font`/`font_path` still overrides it.
HOUSE_FONT = r"C:\Windows\Fonts\comicbd.ttf"

# How much of a `face_boxes` rectangle a shape's BODY may sit on before it counts as covering the
# face. Lettering lives next to faces, not miles away from them: a rim clipping a cheek is ordinary
# comics, and a tail always ends up inside the face box because that is where the mouth is. What is not
# ordinary is a hidden face, so the line is drawn at about a third of the box - a face that is still
# mostly visible reads as a face. Only the body of a shape is measured; the tail is never counted, so
# pointing at a mouth is not a violation. Being able to graze a face is also what stops the solver from
# parking every bubble in the far corner of the panel to avoid one, which reads as lettering that has
# given up on the drawing.
FACE_COVER_MAX = 0.34

# How much air a bubble keeps around its own words, as (multiplier, points) on top of the text inset.
# `box_of` adds it and the wrapper works backwards from it, so the two must agree; keeping them here
# rather than as two literals in two functions is what stops the shape and the line lengths drifting
# apart. It is deliberately small now: every point of slack was a point of panel the bubble claimed for
# nothing, reaching into a face's box and stealing the gap beside the reply.
BOX_SLACK = (1.03, 11.0)


def face_cover(rect, faces: list) -> float:
    """Worst fraction of any face box that `rect` sits on, 0.0 when it touches none."""
    if not rect or not faces:
        return 0.0
    return max((((rect & f).get_area() / f.get_area()) if f.get_area() > 0 else 0.0) for f in faces)


def face_excess(rect, faces: list) -> float:
    """Square points of a shape that sit on faces PAST the allowance. Zero for a graze, so a slot that
    clips a face's edge scores like a clean one instead of being pushed to the far side of the panel."""
    if not rect or not faces:
        return 0.0
    return sum(max(0.0, ((rect & f).get_area() - FACE_COVER_MAX * f.get_area())) for f in faces)


# Where the art is quiet, type is free. This comes from the panel's own pixels: a patch of wall, fog or
# sky holds almost no line detail and a body holds a great deal, and `face_boxes` says nothing about
# either. It is why a caption that had a whole flat wall available still landed on a character's coat -
# as far as the layout was concerned the wall and the woman were the same thing. Used as a PREFERENCE
# only: a face outranks a quiet patch every time, and the two rules a panel is judged by never change.
BUSY_ART = 0.22      # mean line detail under a shape before it counts as sitting ON the art: a wall
                     # measures ~0.05, real drawing 0.3-0.9, so this separates the two without flinching
QUIETER = 0.5        # how much quieter another slot has to be to be worth moving a shape to
INK_REF = 64.0       # the edge magnitude that means "packed with line", set by measuring real panels


def region_ink(ink, rect, bounds, cols: int = 16, rows: int = 16) -> float:
    """Mean `ink` under `rect`, read off the coarse grid the render samples once per panel.

    The grid covers the frame window and is indexed by FRACTION of the panel, so a shape's coordinates
    need no conversion - the only way it stays correct when the frame is a window slid around a larger
    drawing rather than the whole of it.
    """
    if not ink or not rect:
        return 0.0
    w = max(bounds.width, 1e-6)
    h = max(bounds.height, 1e-6)
    x0 = max(0, min(cols - 1, int((rect.x0 - bounds.x0) / w * cols)))
    x1 = max(x0 + 1, min(cols, int(math.ceil((rect.x1 - bounds.x0) / w * cols))))
    y0 = max(0, min(rows - 1, int((rect.y0 - bounds.y0) / h * rows)))
    y1 = max(y0 + 1, min(rows, int(math.ceil((rect.y1 - bounds.y0) / h * rows))))
    cells = [ink[y][x] for y in range(y0, y1) for x in range(x0, x1)]
    return sum(cells) / len(cells) if cells else 0.0


def ink_slots(w: float, h: float, bounds: fitz.Rect, margin: float, placed: list,
              keepout: list = (), ink=None, pad: float = 6.0) -> list:
    """Places a `w` x `h` shape can actually go, quietest first - corners, then edge centres, centre.

    Legality comes first and is the same two rules as always: no face past the allowance, and no one's
    words under the box. Quietness only ranks what is already allowed, and a panel with no recorded
    faces still gets its flat corners.
    """
    cx, cy = bounds.x0 + margin, bounds.y0 + margin
    right, bottom = bounds.x1 - margin - w, bounds.y1 - margin - h
    mid_x, mid_y = (bounds.x0 + bounds.x1 - w) / 2, (bounds.y0 + bounds.y1 - h) / 2
    spots = [("top-left", cx, cy), ("top-right", right, cy), ("bottom-left", cx, bottom),
             ("bottom-right", right, bottom), ("top-centre", mid_x, cy),
             ("bottom-centre", mid_x, bottom), ("left-centre", cx, mid_y),
             ("right-centre", right, mid_y), ("centre", mid_x, mid_y)]
    out = []
    for name, x, y in spots:
        r = fitz.Rect(x, y, x + w, y + h)
        if r.width > bounds.width or r.height > bounds.height:
            continue
        if face_excess(r + (-pad, -pad, pad, pad), keepout) > 0:
            continue
        if any(r.intersects(text_area(p, (0.1, 0.12))) for p in placed):
            continue
        out.append((region_ink(ink, r, bounds), name, r))
    out.sort(key=lambda t: t[0])
    return out


# A tail does not have to touch a mouth to work. It has to make the speaker obvious, and that is a
# question of nearness and direction, not of accuracy: a tip sitting beside a head reads perfectly even
# when the tail stops short, and lettering that had to land every tip on a lip would spend the panel's
# air chasing a target it never needs. Two ways a tail can still fail that test, both worth saying out
# loud because nothing else in the render looks at tails: it ends pointing into empty air with the
# nearest head behind the bubble, or it ends in the strip between two heads where either person could
# be the speaker. Distances are percentages of the panel's own width and height, so a wide panel is not
# held to a tighter rule than a narrow one.
TAIL_NEAR = 12      # within this of a head's centre and the bubble plainly belongs to that head
TAIL_SHARED = 6     # two heads this close together in distance are equally likely to be the speaker
TAIL_FAR = 34       # past this, the second head is far enough away that the tail is not confused
TAIL_POINT = 0.70   # how straight down its own line a head has to sit for the tail to name the speaker


def head_of(face):
    """The middle of a recorded face box, in the box's own units: what a reader follows a tail to."""
    return ((face.x0 + face.x1) / 2.0, (face.y0 + face.y1) / 2.0)


def tail_aim(tip, box, faces: list, pw: float, ph: float) -> tuple:
    """Whether a speech tail makes its speaker obvious.

    `tip` and `box` are percentages of the panel, `faces` are rectangles in panel points. Returns
    ("", i) when the tail is plainly somebody's - the tip is near a head, or the tail's own line runs
    into one - ("away", i) when it ends pointing into the picture with no head anywhere along it, and
    ("shared", (i, j)) when it ends between two heads with nothing choosing between them. A head that
    sits between the bubble and its tip counts as pointed at, since that is what a tail passing over
    someone's shoulder looks like. When the panel records no faces the answer is ("", -1), which is a
    `face_boxes` problem and is reported as that elsewhere.
    """
    if not faces or not tip or not box or pw <= 0 or ph <= 0:
        return ("", -1)
    heads = [head_of(f) for f in faces]
    dist = [math.hypot(tip[0] - hx / pw * 100.0, tip[1] - hy / ph * 100.0) for hx, hy in heads]
    order = sorted(range(len(dist)), key=dist.__getitem__)
    near = order[0]
    if dist[near] <= TAIL_NEAR:
        return ("", near)                     # close enough that nobody has to squint
    if len(dist) > 1 and dist[order[1]] - dist[near] < TAIL_SHARED and dist[order[1]] < TAIL_FAR:
        return ("shared", (near, order[1]))    # ends in the strip between two heads
    bx, by = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    ax, ay = tip[0] - bx, tip[1] - by
    la = math.hypot(ax, ay)
    if la < 1e-6:
        return ("", near)                      # no direction to judge: the tip is the bubble
    for i, (hx, hy) in enumerate(heads):
        gx, gy = hx / pw * 100.0 - bx, hy / ph * 100.0 - by
        lg = math.hypot(gx, gy)
        if lg > 1e-6 and (ax * gx + ay * gy) / (la * lg) >= TAIL_POINT:
            return ("", i)                     # following the tail's line lands you on that head
    return ("away", near)


DEFAULT_MAX_CHARS = 24
MIN_FONT = 6.5
MIN_BUBBLE_FONT = 7.0    # below this a printed bubble stops being readable
# The most of a panel one bubble/caption may cover. Type gets smaller before a bubble gets big.
BUBBLE_FRAC = (0.62, 0.42)
CAPTION_FRAC = (0.72, 0.34)
# The longest a line of type may run, as a fraction of the panel's width. The BUBBLE_FRAC pair is the
# bubble's AREA, not two walls: cap both axes separately and a wide-short panel leaves the shape no
# height to work with, so it turns into one fat line floating in a balloon of air.
LINE_FRAC = 0.78
# How tall a bubble may be, as a fraction of the panel's height. Two lines of dialogue have to sit one
# above the other, so a shape taller than this cannot be stacked with the reply no matter where it is
# parked - in a short wide panel that is how one bubble ends up sitting on the other's words. The
# width is deliberately left free: type that spreads sideways reads, type that is squeezed into one
# fat line does not.
PANEL_H_FRAC = 0.45
# The floor a shape steps down to when the alternative is covering a face or obscuring a word. House
# type is TYPE_CEILING and MIN_BUBBLE_FONT is where a bubble stops being pleasant; between them the
# page is still legible, and legible-but-small beats readable-but-buried.
MIN_TYPE_FLOOR = 6.0
# How tall a bubble may be when the panel is too short for the fraction above to hold a whole line of
# dialogue: five lines of type is the smallest block that lets two bubbles stack in a wide strip.
STACK_LINES = 5
# The largest reading type in the book, in points: dialogue, thought and narrator boxes. Set from the
# panel the house liked, and a ceiling rather than a target - a tight panel still steps its type down
# toward MIN_BUBBLE_FONT. Display lettering (sound effects, shouts, cover type) is exempt: it is art,
# not text to read at speed.
TYPE_CEILING = 7.5
READING_STYLES = ("speech", "thought", "whisper", "caption", "narrator")
# What gets lettered in caps. American convention, and the reason the manifest keeps the author's
# wording while the page sets it in uppercase: anything measuring how wide a shape will be has to
# measure the glyphs that will really be drawn, so this is one constant rather than a condition
# written into whichever renderer happens to need it.
UPCASED_STYLES = ("speech", "thought", "whisper", "shout", "sfx", "caption", "narrator")
# Display type - a sound effect, a shout - is allowed above the reading size and is bounded by its own
# shape's AREA budget rather than a point ceiling: an effect is drawn with an outline, and an outline
# only reads at size, so a sound effect has to be big. It cannot go enormous, because the bubble budget
# still applies to the space its words claim.
THOUGHT_PUFF = 0.13      # how far a thought cloud inks outside its own box
# How much of a panel its speech bubbles may cover. Past HALF the panel is words, which is two beats
# wearing one frame: the panel asks to be split rather than the bubbles squeezed - see a panel's
# `split`. Between a third and a half the panel only gets a note: legible, but wordy for one image.
PANEL_LETTERING_FRAC = 0.50
LETTERING_WARN_FRAC = 0.33
# How many WORDS the house allows, from comic_rules.txt §4: 25-35 in a bubble, 50-75 in a panel. The
# area measures above say whether words FIT; these say whether they should have been written at all, and
# they catch what area cannot - a panel can be 15% bubbles by area and still be a wall of type because
# the panel is small. Past the soft line the copy is worth shortening; past the hard line it is a
# verdict: an over-long bubble becomes linked bubbles, an over-long panel becomes two panels.
WORDS_BUBBLE = (25, 35)
WORDS_PANEL = (50, 75)


def word_count(text) -> int:
    """Words in a line or element's text, the way the rules count them."""
    return len(str(text or "").split())
DIALOGUE_STYLES = ("speech", "thought", "whisper", "shout")  # what a panel has to hold; captions are furniture
# How far each shape's ink sits from its own words - also how much of the box is padding, not type.
TEXT_INSET = {"speech": (0.12, 0.12), "thought": (0.16, 0.16), "whisper": (0.12, 0.12),
              "shout": (0.22, 0.24), "caption": (0.04, 0.04), "plain_text": (0.0, 0.0)}

# Styles lettered as a diamond - short, longest in the middle, short again. Only things that hang in the
# air and are spoken: a caption is a block of type on purpose, and page furniture is type set flat.
DIAMOND_STYLES = ("speech", "thought", "whisper", "shout")

_font_cache: dict[str, fitz.Font] = {}


def get_font(font_path: str | None) -> fitz.Font | None:
    if not font_path:
        return None
    if font_path not in _font_cache:
        _font_cache[font_path] = fitz.Font(fontfile=font_path)
    return _font_cache[font_path]


def line_metrics(font: fitz.Font | None = None, font_name: str = "helv") -> tuple:
    """MuPDF's leading for a face: (room for the first line, room for each line after), as multiples
    of the type size - which is what `text_block_height` needs, and which differs from face to face.

    MuPDF sets a textbox by the font's own metrics, so the pair is not universal: the Comic face the
    house type is set in measures 1.685 and 1.394, Impact wants 1.431 and 1.220. Kept as one
    hard-coded pair, the solver sizes every Impact-set display box a fifth taller than the renderer
    needs, and the drawing disagrees with the plan about how much room the words take. Read from the
    face itself, with the measured Comic pair as the fallback for a font MuPDF reports nothing about.
    """
    if font is None:
        return _FIRST_LINE, _NEXT_LINE  # a built-in face: the pair measured against MuPDF, within 1%
    return float(font.ascender) - 2.0 * float(font.descender), float(font.ascender) - float(font.descender)


def text_width(text: str, fontsize: float, font: fitz.Font | None, font_name: str = "helv") -> float:
    if font is not None:
        return font.text_length(text, fontsize=fontsize)
    return fitz.get_text_length(text, fontname=font_name, fontsize=fontsize)


def text_block_height(fontsize: float, n_lines: int, font: fitz.Font | None = None,
                      font_name: str = "helv") -> float:
    """Vertical room MuPDF needs for `n_lines` of `fontsize` text in `font`'s face."""
    first, nxt = line_metrics(font, font_name)
    return fontsize * (first + nxt * max(n_lines - 1, 0))


def wrap_text(text: str, max_chars: int) -> str:
    """Wraps on spaces without ever producing a line wider than `max_chars`."""
    out, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > max_chars:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
        while len(line) > max_chars:  # single word longer than the wrap width
            out.append(line[:max_chars])
            line = line[max_chars:]
    out.append(line)
    return "\n".join(out or [""])


def wrap_text_px(text: str, max_px: float, font: fitz.Font | None, fontsize: float,
                 font_name: str = "helv") -> str:
    """Wraps to a physical width: a line breaks wherever the next word would pass `max_px`."""
    out, line = [], ""
    for word in text.split():
        trial = f"{line} {word}" if line else word
        if line and text_width(trial, fontsize, font, font_name) > max_px:
            out.append(line)
            line = word
        else:
            line = trial
        while text_width(line, fontsize, font, font_name) > max_px and len(line) > 1:
            cut = line.rfind("-", 1, len(line))  # break a compound word at its hyphen, never through it
            if cut < 1 or text_width(line[:cut + 1], fontsize, font, font_name) > max_px:
                lo, hi = 1, len(line)  # no hyphen to help: hard-break it
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if text_width(line[:mid], fontsize, font, font_name) <= max_px:
                        lo = mid
                    else:
                        hi = mid - 1
                cut = lo
            out.append(line[:cut + 1] if line[cut] == "-" else line[:cut])
            line = line[cut + 1:] if line[cut] == "-" else line[cut:]
    if line:
        out.append(line)
    return "\n".join(out or [""])


def pack_text(text: str, max_px: float, max_py: float, font: fitz.Font | None, font_name: str,
              max_size: float, min_size: float = MIN_BUBBLE_FONT, max_chars: int | None = None,
              shape: str = "block"):
    """The largest type that fits `text` into max_px x max_py, plus the line breaks that get it there.

    This is what lets a bubble shrink instead of inflating: the box is bounded and the type flexes.
    `shape="diamond"` letters the result as a bubble should be (see `diamond_shape`), and the shaped
    block - not the plain one - is what the height is measured against, because a diamond is allowed
    to pay one extra line for its shape and a box sized for the shorter block would overflow it.
    """
    size = float(max_size)
    while True:
        src = ("\n".join(wrap_text(line, max_chars) for line in text.splitlines())
               if max_chars else text)  # an authored line length still wins over the width budget
        wrapped = (diamond_shape(src, max_px, font, font_name, size) if shape == "diamond"
                   else wrap_text_px(src, max_px, font, size, font_name))
        n = len(wrapped.splitlines())
        if text_block_height(size, n, font, font_name) <= max_py or size <= min_size:
            return round(size, 2), wrapped
        size = max(min_size, size * 0.92)


# Line widths tried when hunting for the snuggest box, as fractions of the widest line allowed.
_WRAP_LADDER = (1.0, 0.88, 0.76, 0.64, 0.52, 0.42, 0.33, 0.26)
# How many of those settings are offered to the placer per type size. Every one is a search of the
# panel, so this bounds the cost of a hard panel: the tidiest few shapes get tried at each size, and
# the size ladder below is what produces the narrower, taller settings beyond them.
CANDIDATES = 4


def wrap_targets(text: str, wrap_w: float, font: fitz.Font | None, font_name: str, size: float) -> list:
    """Candidate line widths to wrap at, never narrower than the longest word in the text."""
    longest = max((text_width(wd, size, font, font_name) for wd in text.split()), default=0.0)
    floor = min(max(longest + 1.0, wrap_w * 0.16), wrap_w)
    return list(dict.fromkeys(max(wrap_w * f, floor) for f in _WRAP_LADDER))


# How a bubble's type is shaped. Lettered badly, dialogue is a brick with one word left over at the
# bottom; lettered as a house, the lines form a diamond - short, longest in the middle, short again -
# which is why it reads faster as well as looking drawn: the eye returns to a centre, not to a margin.
# Applied to bubbles only. A caption is a rectangle of type on purpose, and an SFX is one word.
DIAMOND_TIP = 0.6    # the shortest line of a diamond, as a fraction of its widest


def diamond_shape(text: str, wrap_w: float, font: fitz.Font | None, font_name: str, size: float) -> str:
    """Wraps `text` and cuts each line's words into the diamond a bubble is lettered in.

    The shape moves breaks, never words: the same words in the same order, and never a line wider than
    plain wrapping would have needed. It is shaped one *authored* line at a time - the breaks a writer
    put in a line are breaths, and joining two of them to tidy the block would undo the thing they were
    there for. It keeps the number of lines wrapping needed whenever the shape fits in them, and pays
    exactly one line more when it does not; a diamond is worth a line of a bubble, and going longer
    than that is what a brick of type with a runt on the bottom is worth.

    Two cases are left as plain wrapping. A two-line setting already ends shorter than it starts, and
    that taper is the diamond at that size. A line containing a word longer than the wrap width cannot
    be cut into a shape without cutting the word, so it keeps the hyphen break instead.
    """
    def w_of(s: str) -> float:
        return text_width(s, size, font, font_name)

    out = []
    for line in text.splitlines() or [""]:
        plain = wrap_text_px(line, wrap_w, font, size, font_name)
        words = line.split()
        n = len(plain.splitlines())
        if n < 3 or any(w_of(wd) > wrap_w for wd in words):
            out.append(plain)
            continue
        tab = word_widths(words, size, font, font_name)

        def tent(count: int, tip: float) -> list:
            centre = (count - 1) / 2.0
            return [wrap_w * (tip + (1.0 - tip) * (1.0 - abs(i - centre) / max(centre, 1e-6)))
                    for i in range(count)]

        # Boldest shape first. One extra line is worth paying to get the shape; two is not, and an
        # even block is worth no lines at all. When nothing reads as a diamond, the balanced block
        # (tip 1.0) is kept: lines of equal length with no runt left at the bottom still beat a wedge.
        for count, tip in ((n, DIAMOND_TIP), (n, 0.78), (n, 0.9),
                           (n + 1, DIAMOND_TIP), (n + 1, 0.78), (n + 1, 0.9), (n, 1.0)):
            got = _fill_diamond(words, tent(count, tip), tab)
            if got and (tip == 1.0 or count == n or peaked([w_of(g) for g in got])):
                out.append("\n".join(got))
                break
        else:
            out.append(plain)
    return "\n".join(out)


def peaked(widths: list) -> bool:
    """Whether a block of line widths reads as a diamond: its longest line sits inside the block and
    both ends are shorter than it. A line as wide as the middle at the top or the bottom is a brick
    however tidy the lines look, so this is what an extra line of a bubble is bought for."""
    if len(widths) < 3:
        return False
    top = max(widths)
    return widths[0] < top and widths[-1] < top and widths.index(top) not in (0, len(widths) - 1)


def word_widths(words: list, size: float, font: fitz.Font | None, font_name: str) -> list:
    """`w[i][j]` is how wide words i..j-1 set, so the shaping search measures each run of words once.

    Held between the attempts because the shape of a line does not change how wide its words are: the
    same table serves every width the search tries, and a long line of dialogue would otherwise be
    re-measured a thousand times over.
    """
    key = (tuple(words), round(size, 3), font_name, id(font))
    tab = _width_cache.get(key)
    if tab is None:
        tab = [[text_width(" ".join(words[i:j]), size, font, font_name)
                for j in range(i + 1, len(words) + 1)] for i in range(len(words))]
        _width_cache.clear()
        _width_cache[key] = tab
    return tab


_width_cache: dict = {}


def _fill_diamond(words: list, wide: list, w: list) -> list | None:
    """Split `words` across exactly `len(wide)` lines so each lands as near its own width as possible.

    Filling greedily is the obvious way and it is wrong: the first line takes all it is allowed, the
    middle is left with whatever remains, and the block comes out a wedge - long, shorter, shortest -
    instead of a diamond. The split is chosen instead as the one that leaves the *type* nearest the
    shape, line by line, with the line's width as a hard ceiling (nothing may set wider than plain
    wrapping needed) and every word landing in exactly one line.

    So it is a shortest-path over (word, line) pairs: 40 words across 6 lines is a few thousand adds,
    and the word widths come from a table so nothing is measured twice. Returns None when the shape
    cannot carry the words at all, which is the caller's cue to try a blunter profile.
    """
    m, n = len(words), len(wide)
    if m < n:
        return None
    best = [[math.inf] * (n + 1) for _ in range(m + 1)]
    nxt = [[0] * (n + 1) for _ in range(m + 1)]
    best[m][n] = 0.0
    for i in range(m, -1, -1):
        for k in range(n - 1, -1, -1):
            if i + (n - k) > m:                       # not enough words left to fill the lines left
                continue
            for j in range(i + 1, m - (n - k - 1) + 1):
                run, cap = w[i][j - i - 1], wide[k]
                if run > cap or best[j][k + 1] == math.inf:
                    continue
                # Cost is the type's distance from the shape, not the page's: a line at 95% of a
                # ceiling it is allowed to touch is a perfect hit, so the ceiling is a limit and the
                # profile is the target.
                gap = (run - cap) / cap
                if best[j][k + 1] + gap * gap < best[i][k]:
                    best[i][k], nxt[i][k] = best[j][k + 1] + gap * gap, j
    if best[0][0] == math.inf:
        return None
    out, i = [], 0
    for k in range(n):
        out.append(" ".join(words[i:nxt[i][k]]))
        i = nxt[i][k]
    return out


def wrap_keeping_breaks(text: str, wrap_w: float, font: fitz.Font | None, font_name: str,
                        size: float) -> str:
    """Wraps every authored line on its own, so a break the writer set is never un-set. The ladder
    below still chooses how each of those lines breaks, but nothing is ever joined back across one."""
    return "\n".join(wrap_text_px(line, wrap_w, font, size, font_name) for line in text.splitlines())


def fit_words(text: str, budget: tuple, wrap_w: float, font: fitz.Font | None, font_name: str,
              max_size: float, min_size: float, box_of, max_chars: int | None = None,
              aspect_target: float = 1.9, area: float | None = None, place=None,
              shape: str = "block"):
    """The largest type whose *snuggest* box fits `budget`, and the wrapping that gets it there.

    `box_of(wrapped, size)` reports the box a string needs at that size. At each size the wraps that
    fit are ranked - smallest area, penalised for straying from a shape that reads like the style (a
    bubble roughly `aspect_target` times wider than tall) - so the shape hugs its words instead of
    filling the budget. `budget` is the box's wall; when `area` is given it is the real limit instead,
    because two per-axis walls in a wide-short panel force one fat line of type into a balloon of air.
    The authored `max_size` is a ceiling, never a floor; type steps down toward `min_size` before a
    box is ever allowed to grow. Returns (size, wrapped, fits) - `fits` is False when even `min_size`
    needs more room than `budget`.

    `place(w, h, wrapped, size)` is the panel's veto: sizing a bubble and finding anywhere to put it
    are one problem, not two, so when it is supplied the ranked candidates are offered to it in order
    and the first one it can park without covering a face or burying a word is the answer. A bubble
    that is too wide for the gap beside the reply then loses its turn to a narrower, taller setting of
    the same words, which is exactly the trade a letterer makes by hand.
    """
    box_w, box_h = budget
    cap = wrap_w
    if max_chars:  # an authored line length caps the line, it does not decide it
        cap = min(wrap_w, max(text_width("n" * int(max_chars), float(max_size), font, font_name), 24.0))
    size, fallback, roomiest = float(max_size), None, None
    while True:
        targets = wrap_targets(text, cap, font, font_name, size)
        cands, least_bad, worst = [], None, float("inf")
        for tw in targets:
            capped = ("\n".join(wrap_text(line, max_chars) for line in text.splitlines())
                      if max_chars else text)  # an authored cap limits a line's length; it does not
            wrapped = (diamond_shape(capped, tw, font, font_name, size) if shape == "diamond"
                       else wrap_keeping_breaks(capped, tw, font, font_name, size))
            w, h = box_of(wrapped, size)
            over = max(w / box_w, h / box_h) if area is None else max((w * h) / area, w / box_w, h / box_h)
            if over <= 1.0:
                # A break the writer put in the line is a breath, not a suggestion: a candidate that
                # keeps those lines intact beats one that re-cuts them to look tidier.
                torn = sum(1 for ln in text.splitlines()
                           if text_width(ln, size, font, font_name) > tw)
                score = (w * h * math.exp(1.2 * abs(math.log((w / max(h, 1.0)) / aspect_target)))
                         * math.exp(torn))
                cands.append((score, w, h, wrapped))
            if over < worst:
                worst, least_bad = over, wrapped
        if cands:
            # The shapes this text can be set in, tidiest first - not one winner. The score knows which
            # box looks right; only placement knows whether that box has anywhere to sit, and a
            # narrower bubble that lands beats a prettier one that has to sit on someone's words.
            cands.sort(key=lambda c: c[0])
            if roomiest is None:
                roomiest = (size, cands[0][3])
            for _, w, h, wrapped in cands[:CANDIDATES]:
                if place is None or place(w, h, wrapped, size):
                    return round(size, 2), wrapped, True
        fallback = cands[0][3] if cands else least_bad
        if size <= min_size:
            # When a shape was rejected everywhere, the type was never the problem and shrinking it is
            # dishonest: hand back the tidiest box at the largest size that could set the words and let
            # the caller say what is really short here, which is the room.
            if place is not None and roomiest is not None:
                return round(roomiest[0], 2), roomiest[1], True
            return round(size, 2), fallback, False
        size = max(min_size, size * 0.92)


def fit_textbox(page: fitz.Page, rect: fitz.Rect, text: str, fontname: str, font_path: str | None,
                fontsize: float, align: int, color: tuple, min_size: float = MIN_FONT, rotate: int = 0):
    """Writes `text` into `rect`, shrinking 0.5pt at a time until MuPDF draws every line.

    Returns (used_fontsize, fits). Unlike a bare insert_textbox, text is never silently dropped:
    if it still cannot fit at `min_size` the call reports fits=False so the caller can warn.
    """
    size = float(fontsize)
    while True:
        rv = page.insert_textbox(rect, text, fontsize=size, fontname=fontname, fontfile=font_path,
                                 align=align, color=color, rotate=rotate)
        if rv >= 0 or size <= min_size:
            return size, rv >= 0
        size = max(min_size, round(size - 0.5, 2))


# ---------------------------------------------------------------- geometry helpers

def text_room(rect: fitz.Rect, bounds: fitz.Rect, inner: tuple = (0.0, 0.0), margin: float = 1.0) -> fitz.Rect:
    """Slides a shape only as far as its *words* require, never further.

    A panel is composed on its own page and clipped by its frame, so a bubble or narrator box is
    allowed to hang over the edge - comics do that on purpose, and it buys room for the layout.
    What must never leave the panel is the text: `inner` is the shape's own text inset as fractions
    of its width and height, and the shape is moved just far enough for that inner rectangle to sit
    inside the frame. `margin` is the air kept between the words and the border.
    """
    ix, iy = inner
    r = fitz.Rect(rect)
    if r.width <= 0 or r.height <= 0:
        return r
    if r.x0 + r.width * ix < bounds.x0 + margin:
        d = bounds.x0 + margin - (r.x0 + r.width * ix)
        r += (d, 0, d, 0)
    if r.y0 + r.height * iy < bounds.y0 + margin:
        d = bounds.y0 + margin - (r.y0 + r.height * iy)
        r += (0, d, 0, d)
    if r.x1 - r.width * ix > bounds.x1 - margin:
        d = (r.x1 - r.width * ix) - (bounds.x1 - margin)
        r -= (d, 0, d, 0)
    if r.y1 - r.height * iy > bounds.y1 - margin:
        d = (r.y1 - r.height * iy) - (bounds.y1 - margin)
        r -= (0, d, 0, d)
    return r


def clamp_rect(rect: fitz.Rect, bounds: fitz.Rect, margin: float = 6.0) -> fitz.Rect:
    """Slides `rect` inside `bounds` without resizing it."""
    r = fitz.Rect(rect)
    if r.x0 < bounds.x0 + margin:
        dx = bounds.x0 + margin - r.x0
        r += (dx, 0, dx, 0)
    if r.x1 > bounds.x1 - margin:
        dx = r.x1 - (bounds.x1 - margin)
        r -= (dx, 0, dx, 0)
    if r.y0 < bounds.y0 + margin:
        dy = bounds.y0 + margin - r.y0
        r += (0, dy, 0, dy)
    if r.y1 > bounds.y1 - margin:
        dy = r.y1 - (bounds.y1 - margin)
        r -= (0, dy, 0, dy)
    return r


def tail_outside_bubble(rect: fitz.Rect, tip: tuple, min_ratio: float = 1.28) -> bool:
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    rx, ry = max(rect.width / 2, 1.0), max(rect.height / 2, 1.0)
    return math.hypot((tip[0] - cx) / rx, (tip[1] - cy) / ry) >= min_ratio


def ensure_external_tip(rect: fitz.Rect, tip: tuple, bounds: fitz.Rect, min_tail_px: float = 22.0) -> tuple:
    """Pushes `tip` out beyond the ellipse edge so a tail can never end inside its own bubble."""
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    rx, ry = max(rect.width / 2, 1.0), max(rect.height / 2, 1.0)
    dx, dy = tip[0] - cx, tip[1] - cy
    if math.hypot(dx / rx, dy / ry) >= 1.25:
        return tip
    if math.hypot(dx, dy) < 1e-3:
        dx, dy = (bounds.x0 + bounds.x1) / 2 - cx, (bounds.y0 + bounds.y1) / 2 - cy
    angle = math.atan2(dy, dx)
    for attempt in (angle, angle + math.pi):
        edge = math.hypot(rx * math.cos(attempt), ry * math.sin(attempt))
        p = (cx + (edge + min_tail_px) * math.cos(attempt), cy + (edge + min_tail_px) * math.sin(attempt))
        if bounds.contains(fitz.Point(p)):
            return p
    return tip


def text_area(rect: fitz.Rect, inner: tuple) -> fitz.Rect:
    """The words inside a shape, i.e. the box shrunk by its own text inset."""
    return fitz.Rect(rect.x0 + rect.width * inner[0], rect.y0 + rect.height * inner[1],
                     rect.x1 - rect.width * inner[0], rect.y1 - rect.height * inner[1])


def resolve_collisions(rect: fitz.Rect, tip: tuple, placed: list, bounds: fitz.Rect,
                       margin: float = 6.0, pad: float = 8.0, report: dict | None = None,
                       keepout: list = (), keepout_pad: float = 1.5, inner: tuple = (0.0, 0.0),
                       order_from: tuple | None = None, ink=None) -> fitz.Rect:
    """Moves `rect` to the nearest slot that misses every already-placed box.

    `keepout` boxes (faces) are dodged tightly, with only `keepout_pad` of air: they are pictures, not
    neighbours, and demanding a bubble's worth of gutter around every face flings a corner caption
    clean across the panel. The search tries small nudges first, so a box that only needs to shuffle
    a few points never jumps to the far side.

    `inner` (the shape's text inset as fractions of itself) unlocks the two freedoms comics actually
    use when a panel is tight: the box may hang over the frame, which the panel page clips, and its
    rim may cross a neighbour's rim - as long as nobody's WORDS are covered. Both are used only after
    every slot that keeps the shapes fully apart and fully inside has failed, in that order.
    """
    w, h = rect.width, rect.height
    ox, oy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2

    def in_order(c: fitz.Rect) -> bool:
        """Dialogue reads top to bottom, so a bubble does not climb back above the one before it -
        unless it is the other character's reply, which sits across from it at the same height. Which
        side a bubble is on is decided by its speaker's mouth, not by where the box ends up parked."""
        if order_from is None:
            return True
        mid = (bounds.x0 + bounds.x1) / 2
        mine = (tip[0] if tip else (c.x0 + c.x1) / 2) < mid
        if mine != (order_from[0] < mid):
            return True
        return (c.y0 + c.y1) / 2 >= order_from[1] - h * 0.4

    def valid(c: fitz.Rect, mode: str = "both") -> bool:
        if not in_order(c):
            return False
        if mode == "both":
            padded = c + (-pad, -pad, pad, pad)
            if any(padded.intersects(p) for p in placed):
                return False
        elif mode == "words":
            # Rims may cross, words may not: my words must miss their ink, and my ink must miss
            # theirs. That is what makes two bubbles sharing an edge readable.
            if any(text_area(c, inner).intersects(p) for p in placed):
                return False
            if any(c.intersects(text_area(p, (0.1, 0.12))) for p in placed):
                return False
        elif mode == "text":
            # The freedom the trade asks for last: one bubble may lie over the blank air inside its
            # neighbour and cross its rim. Nothing is unreadable until a body sits on words, or two
            # sets of words touch - my own words landing on their padding hides nothing, so the upper
            # bubble of a tight pair is allowed to overlap the lower one's empty margin.
            if any(c.intersects(text_area(p, (0.1, 0.12))) for p in placed):
                return False
            if any(text_area(c, inner).intersects(text_area(p, (0.1, 0.12))) for p in placed):
                return False
        # Faces are enforced in every mode; what changes is how much of the neighbour rule is relaxed.
        # But the face rule is "do not hide a face", not "do not come near one": up to FACE_COVER_MAX of
        # the box may sit behind the shape, so a rim crossing a cheek stays a legal slot. Demanding zero
        # contact is what exiled every bubble to the far corner of the panel.
        tight = c + (-keepout_pad, -keepout_pad, keepout_pad, keepout_pad)
        if face_excess(tight, keepout) > 0:
            return False
        return not tip or tail_outside_bubble(c, tip)

    def search(park, scan, mode: str = "both") -> fitz.Rect | None:
        # Rings outwards from where the bubble wanted to be, taking the first slot that is legal. When
        # the drawing was sampled (`ink`), slots that are legal AT THE SAME DISTANCE are ranked by how
        # flat the art under them is: a nudge onto the open wall beats a nudge onto a coat, and the
        # bubble has still moved exactly as far. That is all quietness is ever allowed to decide here.
        for dist in range(4, 76, 4):
            ring = []
            for dx in range(-dist, dist + 1, 4):
                for dy in range(-dist, dist + 1, 4):
                    if max(abs(dx), abs(dy)) != dist:
                        continue
                    cand = park(fitz.Rect(rect.x0 + dx, rect.y0 + dy, rect.x1 + dx, rect.y1 + dy))
                    if valid(cand, mode):
                        if ink is None:
                            return cand
                        ring.append((region_ink(ink, cand, bounds), cand))
            if ring:
                return min(ring, key=lambda t: t[0])[1]

        xs = [rect.x0, scan.x0, scan.x1 - w]
        ys = [rect.y0, scan.y0, scan.y1 - h]
        for p in placed:
            xs += [p.x1 + pad, p.x0 - pad - w]
            ys += [p.y1 + pad, p.y0 - pad - h]
        spots = [(x, y) for x in xs for y in ys]
        for x, y in sorted(spots, key=lambda o: (math.hypot(o[0] + w / 2 - ox, o[1] + h / 2 - oy),
                                                 region_ink(ink, fitz.Rect(o[0], o[1], o[0] + w,
                                                                           o[1] + h),
                                                            bounds) if ink else 0.0)):
            cand = park(fitz.Rect(x, y, x + w, y + h))
            if valid(cand, mode):
                return cand

        best, best_d, step = None, float("inf"), 12.0
        y = scan.y0
        while y + h <= scan.y1:
            x = scan.x0
            while x + w <= scan.x1:
                cand = fitz.Rect(x, y, x + w, y + h)
                d = math.hypot(x + w / 2 - ox, y + h / 2 - oy)
                if valid(cand, mode) and d < best_d:
                    best, best_d = cand, d
                x += step
            y += step
        return park(best) if best is not None else None

    if valid(rect):
        return rect

    inside = (lambda c: clamp_rect(c, bounds, margin),
              fitz.Rect(bounds.x0 + margin, bounds.y0 + margin, bounds.x1 - margin, bounds.y1 - margin),
              False)
    tries = [inside]
    if inner[0] or inner[1]:
        ovx, ovy = w * inner[0], h * inner[1]
        tries.append((lambda c: text_room(c, bounds, inner),
                      fitz.Rect(bounds.x0 - ovx, bounds.y0 - ovy, bounds.x1 + ovx,
                                bounds.y1 + ovy), True))
    # The two rules - never cover a face, never obscure a word - and one freedom: shapes may hang off
    # the frame and be clipped. Tried in order of how little they give up: shapes kept apart and on
    # the panel; shapes allowed past the frame; rims allowed to touch while every word stays clear;
    # and finally anywhere that misses a face, even if a word ends up covered. That last one is a
    # lettering failure the caller reports as a redraw, because the drawing is what is in the way.
    for mode, order in (("both", tries), ("words", reversed(tries)), ("text", reversed(tries)),
                        ("faces", reversed(tries))):
        for park, scan, bleeds in order:
            found = search(park, scan, mode)
            if found is not None:
                if report is not None:
                    report["moved"] = True
                    if bleeds:
                        report["overhang"] = True
                    if mode in ("words", "text"):
                        report["crowded"] = True
                    if mode == "text":
                        # A rim crossing another's rim is worth a note: it reads as merged balloons
                        report["rim_overlap"] = True
                    if mode == "faces":
                        report["words_obscured"] = True
                return found

    if report is not None:
        report["overlaps"] = True
    if not keepout:
        return rect
    # Even a face-free slot nowhere in reach: sit as far off the faces as the panel allows. Score the
    # position the shape would ACTUALLY end up in - a box parked off-frame gets slid back so its words
    # stay on the panel, and that slide is what lands it on a face if it is scored after.
    # Even a face-free slot is nowhere in reach. Score the position the shape would ACTUALLY end up in
    # - a box parked off-frame gets slid back so its words stay on the panel, and that slide is what
    # lands it on a face if it is scored afterwards. Burying a neighbour's words weighs more than
    # grazing a face, because unreadable text is the worse failure, while a face buried whole still
    # loses to a face grazed, so neither rule is simply dropped.
    best, worst = None, None
    step = 8.0
    y = bounds.y0 - h
    while y <= bounds.y1:
        x = bounds.x0 - w
        while x <= bounds.x1:
            cand = text_room(fitz.Rect(x, y, x + w, y + h), bounds, inner)
            bury = (sum((text_area(cand, inner) & text_area(p, (0.1, 0.12))).get_area() for p in placed)
                    + sum((cand & text_area(p, (0.1, 0.12))).get_area() for p in placed))
            touch = face_excess(cand, keepout)
            # Hiding a face outranks obscuring a word, so a slot that keeps the face readable beats a
            # perfect spot sitting on someone's cheek. Weighing the face far above the words makes the
            # scan find that slot by itself instead of quietly preferring the cheek. Contact inside the
            # allowance costs nothing at all (face_excess), so the sweep is free to sit beside a head
            # rather than being thrown to the other side of the panel.
            score = bury + 20.0 * touch
            if touch and report is not None:
                report["face_contact"] = True
            # Ties go to the spot nearest the one the words asked for, not to wherever the sweep
            # happened to start: a bubble parked on the wrong side of the frame belongs to the wrong
            # speaker, which reads as the reply being spoken by the person who was listening.
            d = math.hypot(x + w / 2 - (rect.x0 + w / 2), y + h / 2 - (rect.y0 + h / 2))
            if worst is None or (score, d) < worst:
                best, worst = cand, (score, d)
            x += step
        y += step
    return best if best is not None else rect


def compute_bubble_rect(text: str, tip: tuple, bounds: fitz.Rect, font: fitz.Font | None,
                        fontsize: float = 10.5, direction: str = "above", tail_length: float = 32.0,
                        max_chars: int | None = None, placed: list | None = None,
                        margin: float = 6.0, font_name: str = "helv", inner: tuple = (0.12, 0.12),
                        report: dict | None = None, max_frac: tuple | None = None, puff: float = 0.0,
                        keepout: list = (), side: str = "", order_from: tuple | None = None,
                        ink=None):
    """Sizes a bubble around its own words, anchors it to `tip`, keeps it in the panel, and
    dodges `placed`. `fontsize` is a ceiling: the shape is bounded to `max_frac` of the panel's AREA
    and the type is reduced (to MIN_BUBBLE_FONT at worst) before the bubble is allowed to grow, so a
    panel that is short but wide still gets a bubble that hugs its words instead of a bar of air.
    `inner` is the shape's own text inset, so the box grows to compensate, and `puff` reserves room
    for a shape that inks outside its box (the thought cloud's puffs). `side` parks the box against
    one edge of the panel; left blank, it takes the speaker's own side, whichever side of the frame
    the tail tip is on. Returns (rect, wrapped_text)."""
    frac = tuple(max_frac) if max_frac else BUBBLE_FRAC
    room_w, room_h = max(1 - 2 * inner[0], 0.3), max(1 - 2 * inner[1], 0.3)
    # `frac` is the shape's AREA budget and `LINE_FRAC` the longest line the style allows; the panel's
    # own edges are the only hard walls. Cap the two axes separately instead and a wide-short panel
    # leaves the bubble no height to work with, so it stretches into a bar of air around its words.
    box_w = min(bounds.width - 2 * margin, bounds.width * LINE_FRAC / room_w * 1.06 + 18.0)
    # Height stays a wall even though the budget is an area: a shape taller than PANEL_H_FRAC of the
    # room it has left cannot be stacked with the reply, so in a short wide strip it can only land on
    # someone else's words. "Room left" is the panel minus the band the faces occupy - faces are off
    # limits, so ignoring them asks the shape for height the panel never had. The floor keeps the wall
    # from becoming impossible in a strip too thin for two lines of type.
    free_h = bounds.height
    if keepout:
        def spans(edges: list) -> list:
            """Merged [lo,hi] intervals: one band across the panel, not one per face."""
            out: list = []
            for lo, hi in sorted(edges):
                if out and lo <= out[-1][1] + 1.0:
                    out[-1][1] = max(out[-1][1], hi)
                else:
                    out.append([lo, hi])
            return out

        rows = spans([[k.y0, k.y1] for k in keepout if k.height > 0])
        cols = spans([[k.x0, k.x1] for k in keepout if k.width > 0])
        # A face denies height only across the width it actually occupies, and only outside the graze
        # allowance: a bubble beside the head has room, and one clipping its edge has most of it.
        claim = sum(hi - lo for lo, hi in cols) / max(bounds.width, 1.0)
        free_h = bounds.height - (1.0 - FACE_COVER_MAX) * claim * sum(hi - lo for lo, hi in rows)
    # The extra allowance is in LINES, not fraction: in a short wide strip, 45% of the height can be
    # less than two lines of type, which forces every bubble wide, and two wide bubbles in one strip
    # can only land on each other's words. A block of STACK_LINES lines of type is always allowed if
    # the panel has that much clear height, because a tall narrow bubble is the only shape that can
    # sit beside the reply. On a full-height panel the fraction still governs, so nothing grows there.
    stack_h = min(free_h, text_block_height(MIN_TYPE_FLOOR, STACK_LINES, font, font_name) / room_h
                  + 14.0)
    box_h = min(bounds.height - 2 * margin,
                max(min(free_h, bounds.height * PANEL_H_FRAC), stack_h,
                    text_block_height(MIN_BUBBLE_FONT, 2, font, font_name) / room_h + 14.0))
    area_cap = (bounds.width * frac[0] * (1 - 2 * puff) *
                bounds.height * frac[1] * (1 - 2 * puff))

    def box_of(wrapped: str, size: float) -> tuple:
        """The shape its words need, at the size they are being set in."""
        lines = wrapped.splitlines() or [""]
        widest = max(text_width(ln, size, font, font_name) for ln in lines)
        # Width is what reaches into a face's box and steals the gap beside the reply, so it hugs the
        # words now. Height keeps its padding: a line of type needs its whole line room or MuPDF sets
        # the type smaller, and a shape that is short of height silently costs the page its size.
        return (max(widest / room_w * BOX_SLACK[0] + BOX_SLACK[1], 48.0),
                max(text_block_height(size, len(lines), font, font_name) / room_h + 14.0, 36.0))

    def attempt(chars, floor: float, note: dict, cap: float = 1.0):
        """Sizes the shape and finds anywhere to put it, as one search rather than two.

        `fit_words` offers up the settings this text can be set in, tidiest first, and each one is
        placed and judged where it actually lands. The first setting that keeps its hands off every
        face and every word wins, so a bubble too wide for the gap beside the reply loses its turn to
        a taller, narrower setting of the same words instead of being dropped on top of it.
        """
        found: dict = {}

        def place(w: float, h: float, wrapped: str, size: float):
            """Parks one candidate shape. Returns it when it breaks no rule, None to be tried again
            in another setting."""
            tx, ty = tip
            if direction == "above-left":
                cx, cy = tx - w * 0.35, ty - tail_length - h / 2
            elif direction == "above-right":
                cx, cy = tx + w * 0.35, ty - tail_length - h / 2
            elif direction == "below":
                cx, cy = tx, ty + tail_length + h / 2
            else:  # above
                cx, cy = tx, ty - tail_length - h / 2

            # A bubble belongs to its speaker's side of the frame, not to the middle of the panel.
            # Readers hold the two speakers exactly where the drawing put them - left talking from the
            # left - and a bubble parked dead centre between them belongs to nobody. Whichever side of
            # the frame the mouth is on is that side; `side` overrides it; a bubble too wide to hug
            # keeps its anchor.
            prefer = side if side in ("left", "right") else ("left" if tx < (bounds.x0 + bounds.x1) / 2
                                                             else "right")
            if (side in ("left", "right") or direction in ("above", "below")):
                if w < bounds.width - 2 * margin:
                    cx = bounds.x0 + margin + w / 2 if prefer == "left" else bounds.x1 - margin - w / 2

            natural = clamp_rect(fitz.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), bounds,
                                 margin)  # where the words asked to sit, before anything was dodged
            found.setdefault("wanted", tuple(natural))
            if not (placed or keepout):
                found["clean"] = (natural, wrapped, size, w, h, {})
                return natural
            # A thought cloud inks past its own box, so it has to be parked further from its neighbours.
            flags: dict = {}
            rect = resolve_collisions(natural, tip, placed, bounds, margin,
                                      pad=8.0 + (max(w, h) * puff if puff else 0.0),
                                      keepout=keepout, report=flags, inner=inner,
                                      order_from=order_from, ink=ink)
            found.setdefault("tidiest", (rect, wrapped, size, w, h, flags))
            if "overlaps" not in flags and not flags.get("words_obscured"):
                found["clean"] = (rect, wrapped, size, w, h, flags)
                return rect
            return None

        size, wrapped, roomy = fit_words(
            text, (box_w, box_h), max((box_w - BOX_SLACK[1]) * room_w / BOX_SLACK[0], 12.0) * cap,
            font, font_name, fontsize, floor, box_of, chars, area=area_cap,
            place=place if (placed or keepout) else None, shape="diamond")
        if "clean" not in found:  # nowhere for these words to sit: keep the tidiest box, report the loss
            w, h = box_of(wrapped, size)
            if not roomy:  # every word still draws: only now may the box pass its AREA budget, and
                w, h = min(w, box_w), min(h, box_h)  # even then never the walls the panel imposes
            place(w, h, wrapped, size)
        rect, wrapped, size, w, h, flags = found.get("clean") or found["tidiest"]
        note.update(font_size=size, oversize=not roomy, wanted=found["wanted"],
                    footprint_pct=[round(w / bounds.width * 100, 1),
                                   round(h / bounds.height * 100, 1)])
        return rect, wrapped, flags

    # The trade, in the order the rules ask for it: the words as the writer broke them; then the same
    # type with the authored line lengths let go; then the lines broken narrower, which is what comics
    # actually do when a reply needs the space beside them; and only then a step below the pleasant
    # type floor. Whichever one lands without covering a face or burying a word wins - small type you
    # can read beats perfect type you cannot, and a bubble that keeps its hands off the next one's
    # words is worth a few more lines.
    tries = [(max_chars, MIN_BUBBLE_FONT, 1.0)]
    if max_chars:
        tries.append((None, MIN_BUBBLE_FONT, 1.0))
    tries += [(None, MIN_BUBBLE_FONT, 0.6), (None, MIN_TYPE_FLOOR, 0.6),
              (None, MIN_TYPE_FLOOR, 0.42)]  # narrow columns of type: the only shape that fits beside
                                             # a wide bubble in a short strip
    note: dict = {}
    flags: dict = {}
    for i, (chars, floor, cap) in enumerate(tries):
        note, flags = {}, {}
        rect, wrapped, flags = attempt(chars, floor, note, cap)
        # "crowded" (rims crossing with every word clear) is a free hit and does not count against a
        # try: shapes are allowed to overlap each other, words are not.
        clean = "overlaps" not in flags and not flags.get("words_obscured")
        if clean or not (placed or keepout) or i + 1 == len(tries):
            break
    if report is not None:
        report.update(note)
        report.update(flags)
        if chars is None and max_chars:
            report["lines_rebroken"] = True
        if cap < 1.0:
            report["reflowed"] = True
    return rect, wrapped


def compute_caption_rect(text: str, bounds: fitz.Rect, font: fitz.Font | None, fontsize: float = 9.0,
                         corner: str = "top-left", max_chars: int | None = None, margin: float = 3.0,
                         placed: list | None = None, font_name: str = "helv", report: dict | None = None,
                         max_frac: tuple | None = None, keepout: list = (), ink=None):
    """Sizes a narrator box to its text and pins it to a panel corner. Like a bubble it is bounded
    to `max_frac` of the panel and its type flexes to stay there. The box itself may sit flush with
    - even hang over - the frame, because the panel page clips it; only its words are held inside.
    Returns (rect, wrapped)."""
    frac = tuple(max_frac) if max_frac else CAPTION_FRAC
    pad_x, pad_y = 10.0, 7.0
    box_w = min(bounds.width * frac[0], bounds.width - 2 * margin)
    box_h = min(bounds.height * frac[1], bounds.height - 2 * margin)

    def box_of(wrapped: str, size: float) -> tuple:
        lines = wrapped.splitlines() or [""]
        widest = max(text_width(ln, size, font, font_name) for ln in lines)
        return (max(widest + 2 * pad_x, 40.0),
                text_block_height(size, len(lines), font, font_name) + 2 * pad_y + 4)

    found: dict = {}

    def parked(w: float, h: float) -> fitz.Rect:
        """Where a `w` x `h` box goes in the corner it was written in."""
        x0 = bounds.x1 - margin - w if corner.endswith("right") else bounds.x0 + margin
        y0 = bounds.y1 - margin - h if corner.startswith("bottom") else bounds.y0 + margin
        return fitz.Rect(x0, y0, x0 + w, y0 + h)

    def quiet_slot(w: float, h: float, natural: fitz.Rect):
        """The flattest legal slot for this box, or None if the authored corner is already legible.

        The corner is where the reader expects the establishing caption, so it is the starting point and
        not the answer: when the drawing there is a body, a crowd, a wall of machinery, the same box on
        the flat wall beside it is strictly easier to read, and the authorship said where in the page the
        caption goes, not that it should be buried. Only a slot that is genuinely quieter wins, so a
        panel of flat art is left exactly where it was written.
        """
        if ink is None:
            return None
        busy = region_ink(ink, natural, bounds)
        if busy <= BUSY_ART:
            return None
        for score, name, spot in ink_slots(w, h, bounds, margin, placed or [], keepout, ink):
            if score <= busy * QUIETER:
                return name, spot
        return None

    def place(w: float, h: float, wrapped: str, size: float):
        """Parks one setting of the caption: the chosen corner first, then anywhere in the panel that
        keeps its words off every face and every bubble. A narrator box is a rectangle with no tail and
        no speaker, so nothing about it belongs to a corner in particular - the corner is a preference
        that the drawing is allowed to overrule."""
        natural = parked(w, h)
        found.setdefault("wanted", tuple(natural))
        quiet = quiet_slot(w, h, natural)
        if quiet:
            quiet, natural = quiet
        if not (placed or keepout):
            found["clean"] = (natural, wrapped, size, w, h, {})
            found["slot"] = quiet
            return natural
        flags: dict = {}
        rect = resolve_collisions(natural, (), placed or [], bounds, margin=margin, pad=6.0,
                                  keepout=keepout, report=flags,
                                  inner=(pad_x / max(w, 1.0), pad_y / max(h, 1.0)), ink=ink)
        # A narrator box that ended up on the far side of the panel is not in its corner any more, and
        # the reader reads the corner: it is the establishing caption, where the scene is being named.
        # So a box that had to be thrown a long way loses its turn to the next setting of the same
        # words, which is narrower and can stay put. A nudge is not a rejection - dodging an inch of
        # hair is what the corner is for.
        flung = max(abs(rect.x0 - natural.x0) / max(bounds.width, 1.0),
                    abs(rect.y0 - natural.y0) / max(bounds.height, 1.0))
        # The same reasoning applies to the drawing. A box set so wide that it can only land on a body
        # is not a winner: the next setting down is narrower and takes the flat corner, which is the
        # better lettering even though it is a wider block of type. If nothing quiet exists anywhere in
        # the panel the crowded setting is kept - legible type on a busy page beats a chase that never
        # ends, and a caption is not the thing to blame for a crowded drawing.
        buried = (quiet is None and ink is not None and region_ink(ink, rect, bounds) > BUSY_ART
                  and any(score <= region_ink(ink, rect, bounds) * QUIETER
                          for score, _n, _r in ink_slots(w, h, bounds, margin, placed or [],
                                                         keepout, ink)))
        if ("overlaps" not in flags and not flags.get("words_obscured") and flung <= 0.06
                and not buried):
            found["clean"] = (rect, wrapped, size, w, h, flags)
            found["slot"] = quiet
            return rect
        found.setdefault("tidiest", (rect, wrapped, size, w, h, flags))
        return None

    size, wrapped, roomy = fit_words(text, (box_w, box_h), max(box_w - 2 * pad_x, 12.0), font,
                                     font_name, fontsize, MIN_FONT, box_of, max_chars,
                                     place=place if (placed or keepout) else None)
    if "clean" not in found:
        w, h = box_of(wrapped, size)
        if not roomy:
            w = min(w, bounds.width - 2 * margin)
        place(w, h, wrapped, size)
    rect, wrapped, size, w, h, flags = found.get("clean") or found["tidiest"]
    if report is not None:
        report.update(flags)
        report["font_size"] = size
        report["oversize"] = not roomy
        report["footprint_pct"] = [round(w / bounds.width * 100, 1), round(h / bounds.height * 100, 1)]
        if found.get("slot"):  # the corner it was written in was busy art; say where it went instead
            report["slot"] = found["slot"]

    rect = parked(w, h)                       # where the authored corner puts this setting
    if report is not None:
        report["wanted"] = tuple(rect)
    slot = quiet_slot(w, h, rect)              # ... and where the drawing says it should really go
    if slot:
        found["slot"], rect = slot
    if placed or keepout:
        rect = resolve_collisions(rect, (), placed or [], bounds, margin=margin, pad=6.0,
                                  keepout=keepout, report=report,
                                  inner=(pad_x / max(w, 1.0), pad_y / max(h, 1.0)), ink=ink)
    return rect, wrapped


# ---------------------------------------------------------------- demand


def union_area(rects: list) -> float:
    """Area covered by a set of rectangles, counted once however much they overlap."""
    total = 0.0
    for n in range(1, len(rects) + 1):
        for group in itertools.combinations(rects, n):
            r = fitz.Rect(group[0])
            for other in group[1:]:
                r &= other
                if r.is_empty:
                    break
            if not r.is_empty:
                total += r.get_area() * (1 if n % 2 else -1)
    return total


def lettering_frac(text: str, bounds: fitz.Rect, style: str = "speech", font: fitz.Font | None = None,
                   fontsize: float = 10.5, font_name: str = "helv", inner: tuple = (0.12, 0.12),
                   max_chars: int | None = None, puff: float = 0.0) -> float:
    """The share of a panel these words genuinely need at readable type.

    The same sizing code that lays the shape out runs against a panel that is tall enough to hold
    anything, with only the bubble's sane maximum width still enforced. So this is what the words ask
    for, not the compromise a full panel forced: type stays at its authored size instead of being
    squeezed to fit, and the box is never clipped by the frame it will later fight with. Above
    PANEL_LETTERING_FRAC the panel is carrying more than one beat and wants splitting in two.
    """
    rep: dict = {}
    tall = fitz.Rect(bounds.x0, bounds.y0 - 4 * bounds.height, bounds.x1, bounds.y1 + 4 * bounds.height)
    if style == "caption":
        compute_caption_rect(text, tall, font, fontsize or 9.0, max_chars=max_chars,
                             font_name=font_name, report=rep, max_frac=(CAPTION_FRAC[0], 0.98))
    else:
        compute_bubble_rect(text, (tall.width / 2, tall.y1 - 40.0), tall, font, fontsize,
                            max_chars=max_chars, font_name=font_name, inner=inner, report=rep,
                            max_frac=(BUBBLE_FRAC[0], 0.98), puff=puff)
    wanted = rep.get("wanted")
    return round(fitz.Rect(wanted).get_area() / bounds.get_area(), 3) if wanted else 0.0


# ---------------------------------------------------------------- shapes

def draw_speech(page: fitz.Page, rect: fitz.Rect, tip: tuple | None, fill: tuple, stroke: tuple,
                dashed: bool = False, width: float = 1.6, bounds: fitz.Rect | None = None) -> fitz.Rect:
    """Ellipse with the tail cut into the same path, so the cone meets the rim cleanly."""
    shape = page.new_shape()
    if tip:
        tip = ensure_external_tip(rect, tip, bounds or (rect + (-200, -200, 200, 200)))
        cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
        rx, ry = rect.width / 2, rect.height / 2
        angle = math.atan2(tip[1] - cy, tip[0] - cx)
        gap, steps = 0.18, 64
        start, span = angle + gap, 2 * math.pi - 2 * gap
        pts = [fitz.Point(cx + rx * math.cos(start + span * i / steps),
                          cy + ry * math.sin(start + span * i / steps)) for i in range(steps + 1)]
        pts.append(fitz.Point(tip))
        shape.draw_polyline(pts)
    else:
        shape.draw_oval(rect)
    shape.finish(color=stroke, fill=fill, width=width, dashes="[3 2]" if dashed else None)
    shape.commit()
    return rect


def draw_thought(page: fitz.Page, rect: fitz.Rect, tip: tuple | None, fill: tuple, stroke: tuple) -> fitz.Rect:
    """Scalloped cloud: puffs ringing the ellipse, plus shrinking puffs toward the thinker."""
    shape = page.new_shape()
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    rx, ry = rect.width / 2, rect.height / 2
    puff_r = max(rect.width, rect.height) * THOUGHT_PUFF
    ring_rx, ring_ry = max(rx - puff_r * 0.45, 1.0), max(ry - puff_r * 0.45, 1.0)
    puffs = [fitz.Point(cx + ring_rx * math.cos(2 * math.pi * i / 14),
                        cy + ring_ry * math.sin(2 * math.pi * i / 14)) for i in range(14)]
    for p in puffs:
        shape.draw_circle(p, puff_r)
    shape.finish(color=stroke, fill=fill, width=2.2)
    for p in puffs:
        shape.draw_circle(p, max(puff_r - 1.3, 0.5))
    shape.draw_oval(fitz.Rect(cx - ring_rx, cy - ring_ry, cx + ring_rx, cy + ring_ry))
    shape.finish(color=None, fill=fill)

    if tip:
        angle = math.atan2(tip[1] - cy, tip[0] - cx)
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        outer = math.hypot(ring_rx * cos_a, ring_ry * sin_a) + puff_r
        gap = max(math.hypot(tip[0] - cx, tip[1] - cy) - outer, 16.0)
        for frac, radius in [(0.22, 5.0), (0.55, 3.5), (0.88, 2.0)]:
            d = outer + gap * frac
            shape.draw_circle(fitz.Point(cx + d * cos_a, cy + d * sin_a), radius)
        shape.finish(color=stroke, fill=fill, width=1.4)
    shape.commit()
    pad = max(rect.width, rect.height) * 0.08
    return rect + (-pad, -pad, pad, pad)


def draw_shout(page: fitz.Page, rect: fitz.Rect, fill: tuple, stroke: tuple, spikes: int = 14) -> fitz.Rect:
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    rx, ry = rect.width / 2, rect.height / 2
    pts = []
    for i in range(spikes * 2):
        theta = 2 * math.pi * i / (spikes * 2)
        scale = 1.0 if i % 2 == 0 else 0.62
        pts.append(fitz.Point(cx + rx * scale * math.cos(theta), cy + ry * scale * math.sin(theta)))
    shape = page.new_shape()
    shape.draw_polyline(pts)
    shape.finish(color=stroke, fill=fill, width=2.0, closePath=True)
    shape.commit()
    return rect


def draw_caption(page: fitz.Page, rect: fitz.Rect, fill: tuple, stroke: tuple, opacity: float = 1.0) -> fitz.Rect:
    page.draw_rect(rect, color=stroke if opacity >= 1.0 else None, fill=fill, width=1.6, fill_opacity=opacity)
    return rect


def draw_outlined_text(page: fitz.Page, pos: tuple, text: str, fontname: str, font_path: str | None,
                       fontsize: float, angle_deg: float = 0.0, fill: tuple = (1.0, 0.88, 0.12),
                       outline: tuple | None = (0, 0, 0), shadow: tuple | None = (0.15, 0.15, 0.15),
                       stroke_px: float = 1.6, shadow_offset: tuple = (2.2, 2.2)) -> None:
    """Inked display type: drop shadow, 12-way outline, then the fill, all rotated about `pos`."""
    pt = fitz.Point(pos)
    morph = (pt, fitz.Matrix(angle_deg))
    kw = {"fontname": fontname, "fontfile": font_path, "fontsize": fontsize, "morph": morph}
    if shadow is not None:
        page.insert_text(fitz.Point(pt.x + shadow_offset[0], pt.y + shadow_offset[1]), text,
                         color=shadow, **kw)
    if outline is not None and stroke_px > 0:
        for i in range(12):
            a = 2 * math.pi * i / 12
            page.insert_text(fitz.Point(pt.x + stroke_px * math.cos(a), pt.y + stroke_px * math.sin(a)),
                             text, color=outline, **kw)
    page.insert_text(pt, text, color=fill, **kw)


def draw_sfx_path(page: fitz.Page, text: str, start: tuple, end: tuple, fontname: str,
                  font_path: str | None, font: fitz.Font | None, fontsize_start: float = 28.0,
                  fontsize_end: float = 16.0, arc_height: float = -30.0, fill: tuple = (1.0, 0.88, 0.12),
                  outline: tuple | None = (0, 0, 0), letter_spacing: float = 1.08,
                  bounds: fitz.Rect | None = None) -> fitz.Rect:
    """Sound effect lettering along a bezier arc: glyphs rotate to the tangent and taper in size."""
    p0, p2 = fitz.Point(start), fitz.Point(end)
    mid = fitz.Point((p0.x + p2.x) / 2, (p0.y + p2.y) / 2)
    dx, dy = p2.x - p0.x, p2.y - p0.y
    chord = math.hypot(dx, dy) or 1.0
    p1 = fitz.Point(mid.x - dy / chord * arc_height, mid.y + dx / chord * arc_height)

    def at(t: float) -> fitz.Point:
        u = 1.0 - t
        return fitz.Point(u * u * p0.x + 2 * u * t * p1.x + t * t * p2.x,
                          u * u * p0.y + 2 * u * t * p1.y + t * t * p2.y)

    def tangent_deg(t: float) -> float:
        u = 1.0 - t
        return -math.degrees(math.atan2(2 * u * (p1.y - p0.y) + 2 * t * (p2.y - p1.y),
                                        2 * u * (p1.x - p0.x) + 2 * t * (p2.x - p1.x)))

    samples = 60
    pts = [at(i / samples) for i in range(samples + 1)]
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y))
    arc = cum[-1] or 1.0

    def t_at(dist: float) -> float:
        dist = max(0.0, min(dist, arc))
        for i in range(1, len(cum)):
            if cum[i] >= dist:
                seg = (cum[i] - cum[i - 1]) or 1.0
                return ((i - 1) + (dist - cum[i - 1]) / seg) / samples
        return 1.0

    chars = list(text)
    n = max(len(chars) - 1, 1)
    sizes = [fontsize_start + (fontsize_end - fontsize_start) * (i / n) for i in range(len(chars))]
    advances = [text_width(ch, sz, font) * letter_spacing for ch, sz in zip(chars, sizes)]
    cursor = max(0.0, (arc - sum(advances)) / 2)
    xs, ys = [], []
    for ch, sz, adv in zip(chars, sizes, advances):
        t = t_at(cursor + adv * 0.45)
        pos = at(t)
        draw_outlined_text(page, pos, ch, fontname, font_path, sz, tangent_deg(t), fill, outline,
                           stroke_px=max(1.3, sz * 0.075))
        xs += [pos.x - sz * 0.6, pos.x + sz * 0.6]
        ys += [pos.y - sz * 0.8, pos.y + sz * 0.6]
        cursor += adv
    return fitz.Rect(min(xs), min(ys), max(xs), max(ys)) if xs else fitz.Rect()
