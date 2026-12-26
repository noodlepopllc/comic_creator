import math
import textwrap
import pymupdf


def _clamp_rect(rect, bounds, margin=6.0):
    """Shifts `rect` inside `bounds` (with `margin`) without changing its width or height."""
    r = pymupdf.Rect(rect)
    if r.x0 < bounds.x0 + margin:
        dx = (bounds.x0 + margin) - r.x0
        r += (dx, 0, dx, 0)
    if r.x1 > bounds.x1 - margin:
        dx = r.x1 - (bounds.x1 - margin)
        r -= (dx, 0, dx, 0)
    if r.y0 < bounds.y0 + margin:
        dy = (bounds.y0 + margin) - r.y0
        r += (0, dy, 0, dy)
    if r.y1 > bounds.y1 - margin:
        dy = r.y1 - (bounds.y1 - margin)
        r -= (0, dy, 0, dy)
    return r


def _tail_outside_bubble(rect, tail_tip, min_ratio=1.28):
    """Returns True only if `tail_tip` is strictly outside the bubble ellipse by `min_ratio`."""
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    rx, ry = max(rect.width / 2, 1.0), max(rect.height / 2, 1.0)
    norm_dist = math.hypot((tail_tip[0] - cx) / rx, (tail_tip[1] - cy) / ry)
    return norm_dist >= min_ratio


def _ensure_external_tip(rect, tail_tip, bounds, min_tail_px=22.0):
    """Guarantees `tail_tip` sits cleanly outside `rect`; flips outward if necessary."""
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    rx, ry = max(rect.width / 2, 1.0), max(rect.height / 2, 1.0)
    dx, dy = tail_tip[0] - cx, tail_tip[1] - cy
    norm_dist = math.hypot(dx / rx, dy / ry)

    if norm_dist >= 1.25:
        return tail_tip

    if math.hypot(dx, dy) < 1e-3:
        dx = (bounds.x0 + bounds.x1) / 2 - cx
        dy = (bounds.y0 + bounds.y1) / 2 - cy
    angle = math.atan2(dy, dx)

    edge_r = math.hypot(rx * math.cos(angle), ry * math.sin(angle))
    new_x = cx + (edge_r + min_tail_px) * math.cos(angle)
    new_y = cy + (edge_r + min_tail_px) * math.sin(angle)

    if not bounds.contains(pymupdf.Point(new_x, new_y)):
        opp = angle + math.pi
        edge_r = math.hypot(rx * math.cos(opp), ry * math.sin(opp))
        new_x = cx + (edge_r + min_tail_px) * math.cos(opp)
        new_y = cy + (edge_r + min_tail_px) * math.sin(opp)

    return (new_x, new_y)


def _resolve_collisions(rect, tail_tip, placed_rects, bounds, margin=6.0, pad=8.0, allow_edge_bleed=False):
    """Nudges `rect` until it avoids `placed_rects` AND keeps `tail_tip` outside the bubble."""
    w, h = rect.width, rect.height

    def valid(candidate):
        padded = candidate + (-pad, -pad, pad, pad)
        if any(padded.intersects(existing) for existing in placed_rects):
            return False
        return _tail_outside_bubble(candidate, tail_tip)

    if valid(rect):
        return rect

    candidates = []
    for existing in placed_rects:
        above = pymupdf.Rect(rect.x0, existing.y0 - pad - h, rect.x0 + w, existing.y0 - pad)
        below = pymupdf.Rect(rect.x0, existing.y1 + pad, rect.x0 + w, existing.y1 + pad + h)
        left = pymupdf.Rect(existing.x0 - pad - w, rect.y0, existing.x0 - pad, rect.y0 + h)
        right = pymupdf.Rect(existing.x1 + pad, rect.y0, existing.x1 + pad + w, rect.y0 + h)
        candidates.extend([above, below, left, right])

    orig_cx, orig_cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    candidates.sort(
        key=lambda c: math.hypot(((c.x0 + c.x1) / 2) - orig_cx, ((c.y0 + c.y1) / 2) - orig_cy)
    )

    for cand in candidates:
        c = cand if allow_edge_bleed else _clamp_rect(cand, bounds, margin=margin)
        if valid(c):
            return c

    step = 12.0
    best_cand = None
    best_dist = float("inf")
    y = bounds.y0 + margin
    while y + h <= bounds.y1 - margin:
        x = bounds.x0 + margin
        while x + w <= bounds.x1 - margin:
            cand = pymupdf.Rect(x, y, x + w, y + h)
            if valid(cand):
                d = math.hypot((x + w / 2) - orig_cx, (y + h / 2) - orig_cy)
                if d < best_dist:
                    best_dist = d
                    best_cand = cand
            x += step
        y += step

    return best_cand if best_cand is not None else rect


def compute_bubble_rect(
    text, tail_tip, panel_rect, font, fontsize=10.5,
    direction="above", tail_length=32.0, max_chars=24, margin=6.0,
    allow_edge_bleed=False, placed_rects=None
):
    """Sizes a bubble to fit `text`, anchors it to `tail_tip`, and avoids `placed_rects`."""
    wrapped = textwrap.fill(text.strip(), width=max_chars)
    lines = wrapped.splitlines() or [""]

    max_line_w = max(font.text_length(line, fontsize=fontsize) for line in lines)
    text_h = len(lines) * (fontsize * 1.25)

    w = min(max(max_line_w * 1.38 + 18, 64.0), panel_rect.width - 2 * margin)
    h = max(text_h * 1.48 + 14, 42.0)

    tx, ty = tail_tip
    if direction == "above-left":
        cx, cy = tx - w * 0.35, ty - tail_length - h / 2
    elif direction == "above-right":
        cx, cy = tx + w * 0.35, ty - tail_length - h / 2
    elif direction == "below":
        cx, cy = tx, ty + tail_length + h / 2
    else:
        cx, cy = tx, ty - tail_length - h / 2

    rect = pymupdf.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)

    if not allow_edge_bleed:
        rect = _clamp_rect(rect, panel_rect, margin=margin)

    if placed_rects:
        rect = _resolve_collisions(
            rect, tail_tip, placed_rects, panel_rect,
            margin=margin, pad=8.0, allow_edge_bleed=allow_edge_bleed
        )

    return rect, wrapped


def _draw_narrator_box(page, text, local_bounds, font, fontname="comic",
                       fontsize=10.0, corner="top-left", max_chars=36,
                       fill=(1.0, 0.96, 0.72), margin=8.0, placed_rects=None):
    """Draws a rectangular narrator caption box anchored to a panel corner."""
    wrapped = textwrap.fill(text.strip(), width=max_chars)
    lines = wrapped.splitlines() or [""]
    max_line_w = max(font.text_length(line, fontsize=fontsize) for line in lines)
    line_h = fontsize * 1.35
    text_h = len(lines) * line_h

    pad_x, pad_y = 10.0, 7.0
    w = min(max_line_w + 2 * pad_x, local_bounds.width - 2 * margin)
    h = text_h + 2 * pad_y

    if corner == "top-right":
        x0 = local_bounds.x1 - margin - w
        y0 = local_bounds.y0 + margin
    elif corner == "bottom-left":
        x0 = local_bounds.x0 + margin
        y0 = local_bounds.y1 - margin - h
    elif corner == "bottom-right":
        x0 = local_bounds.x1 - margin - w
        y0 = local_bounds.y1 - margin - h
    else:
        x0 = local_bounds.x0 + margin
        y0 = local_bounds.y0 + margin

    rect = pymupdf.Rect(x0, y0, x0 + w, y0 + h)
    if placed_rects:
        rect = _resolve_collisions(
            rect, (-9999.0, -9999.0), placed_rects, local_bounds, margin=margin, pad=6.0
        )

    shape = page.new_shape()
    shape.draw_rect(rect)
    shape.finish(color=(0, 0, 0), fill=fill, width=1.6)
    shape.commit()

    # Draw each line via insert_text() so PyMuPDF never silently drops text on tight boxes
    baseline_y = rect.y0 + pad_y + fontsize * 0.92
    for idx, line in enumerate(lines):
        page.insert_text(
            pymupdf.Point(rect.x0 + pad_x, baseline_y + idx * line_h),
            line,
            fontname=fontname,
            fontsize=fontsize,
            color=(0, 0, 0),
        )
    return rect



def _draw_sfx_burst(page, center, rx, ry, text, font, spikes=14, angle_deg=-12,
                    fontname="comicbd", fontsize=22,
                    fill=(1.0, 0.9, 0.15), text_color=(0.85, 0.1, 0.1)):
    """Draws a jagged starburst sound effect with rotated bold lettering guaranteed on top."""
    shape = page.new_shape()
    cx, cy = center
    pts = []
    total_pts = spikes * 2
    for i in range(total_pts):
        theta = (2 * math.pi * i) / total_pts
        scale = 1.0 if i % 2 == 0 else 0.62
        pts.append(pymupdf.Point(cx + rx * scale * math.cos(theta),
                                 cy + ry * scale * math.sin(theta)))

    shape.draw_polyline(pts)
    shape.finish(color=(0, 0, 0), fill=fill, width=2.0, closePath=True)
    shape.commit()  # Commit starburst first so text draws strictly in front

    # Center text baseline at (cx, cy) and rotate around (cx, cy)
    text_w = font.text_length(text, fontsize=fontsize)
    baseline_pt = pymupdf.Point(cx - text_w / 2, cy + fontsize * 0.32)
    pivot = pymupdf.Point(cx, cy)
    rot_matrix = pymupdf.Matrix(angle_deg)

    # Drop shadow + crisp outline + main fill text
    _draw_outlined_text(
        page,
        pos=baseline_pt,
        text=text,
        fontname=fontname,
        fontsize=fontsize,
        angle_deg=angle_deg,
        fill_color=text_color,
        outline_color=(0, 0, 0),
        stroke_px=1.4,
        shadow_offset=(2.2, 2.2),
    )
    return pymupdf.Rect(cx - rx, cy - ry, cx + rx, cy + ry)



def _draw_outlined_text(page, pos, text, fontname="comicbd", fontsize=24,
                        angle_deg=0.0, fill_color=(1.0, 0.88, 0.12),
                        outline_color=(0, 0, 0), shadow_color=(0.15, 0.15, 0.15),
                        stroke_px=1.6, shadow_offset=(2.2, 2.2)):
    """Draws standalone comic SFX lettering with a drop shadow and crisp multi-offset outline."""
    pt = pymupdf.Point(pos)
    mat = pymupdf.Matrix(angle_deg)
    morph = (pt, mat)

    if shadow_color is not None:
        sx, sy = shadow_offset
        page.insert_text(
            pymupdf.Point(pt.x + sx, pt.y + sy), text,
            fontname=fontname, fontsize=fontsize, color=shadow_color, morph=morph
        )

    if outline_color is not None and stroke_px > 0:
        for i in range(12):
            a = (2 * math.pi * i) / 12
            ox = pt.x + stroke_px * math.cos(a)
            oy = pt.y + stroke_px * math.sin(a)
            page.insert_text(
                pymupdf.Point(ox, oy), text,
                fontname=fontname, fontsize=fontsize, color=outline_color, morph=morph
            )

    page.insert_text(
        pt, text, fontname=fontname, fontsize=fontsize, color=fill_color, morph=morph
    )


def _draw_path_sfx(page, text, start_pt, end_pt, font, fontname="comicbd",
                   fontsize_start=28, fontsize_end=16, arc_height=-30.0,
                   fill_color=(1.0, 0.88, 0.12), outline_color=(0, 0, 0),
                   letter_spacing=1.08):
    """
    Renders standalone outlined comic SFX along a quadratic Bezier curve with
    tangent glyph rotation and perspective size tapering.
    """
    p0 = pymupdf.Point(start_pt)
    p2 = pymupdf.Point(end_pt)
    mid = pymupdf.Point((p0.x + p2.x) / 2, (p0.y + p2.y) / 2)

    dx, dy = p2.x - p0.x, p2.y - p0.y
    chord = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / chord, dx / chord
    p1 = pymupdf.Point(mid.x + nx * arc_height, mid.y + ny * arc_height)

    def bezier(t):
        u = 1.0 - t
        return pymupdf.Point(
            u * u * p0.x + 2 * u * t * p1.x + t * t * p2.x,
            u * u * p0.y + 2 * u * t * p1.y + t * t * p2.y,
        )

    def bezier_tangent(t):
        tx = 2 * (1.0 - t) * (p1.x - p0.x) + 2 * t * (p2.x - p1.x)
        ty = 2 * (1.0 - t) * (p1.y - p0.y) + 2 * t * (p2.y - p1.y)
        return math.atan2(ty, tx)

    samples = 100
    arc_pts = [bezier(i / samples) for i in range(samples + 1)]
    cum_len = [0.0]
    for i in range(1, len(arc_pts)):
        cum_len.append(cum_len[-1] + math.hypot(arc_pts[i].x - arc_pts[i - 1].x,
                                                arc_pts[i].y - arc_pts[i - 1].y))
    total_arc = cum_len[-1] or 1.0

    def t_at_dist(dist):
        dist = max(0.0, min(dist, total_arc))
        for i in range(1, len(cum_len)):
            if cum_len[i] >= dist:
                seg = (cum_len[i] - cum_len[i - 1]) or 1.0
                frac = (dist - cum_len[i - 1]) / seg
                return ((i - 1) + frac) / samples
        return 1.0

    chars = list(text)
    n = max(len(chars) - 1, 1)
    sizes = [fontsize_start + (fontsize_end - fontsize_start) * (i / n) for i in range(len(chars))]
    advances = [font.text_length(ch, fontsize=sz) * letter_spacing for ch, sz in zip(chars, sizes)]
    total_text_w = sum(advances)

    cursor = max(0.0, (total_arc - total_text_w) / 2)
    xs, ys = [], []

    for ch, sz, adv in zip(chars, sizes, advances):
        t = t_at_dist(cursor + adv * 0.45)
        pos = bezier(t)
        angle_deg = -math.degrees(bezier_tangent(t))
        _draw_outlined_text(
            page, pos=pos, text=ch, fontname=fontname, fontsize=sz,
            angle_deg=angle_deg, fill_color=fill_color, outline_color=outline_color,
            stroke_px=max(1.3, sz * 0.075), shadow_offset=(2.0, 2.0)
        )
        xs.extend([pos.x - sz * 0.6, pos.x + sz * 0.6])
        ys.extend([pos.y - sz * 0.8, pos.y + sz * 0.6])
        cursor += adv

    return pymupdf.Rect(min(xs), min(ys), max(xs), max(ys)) if xs else pymupdf.Rect()


def _draw_bubble_on_page(page, text, tail_tip, local_bounds, font, fontname="comic",
                         fontsize=10.5, kind="dialog", direction="above",
                         tail_length=32.0, max_chars=24, allow_edge_bleed=False,
                         placed_rects=None):
    """Draws a dialog or thought bubble and returns its final placed `pymupdf.Rect`."""
    rect, wrapped = compute_bubble_rect(
        text, tail_tip, local_bounds, font, fontsize,
        direction, tail_length, max_chars,
        allow_edge_bleed=allow_edge_bleed, placed_rects=placed_rects
    )

    # Guarantee tail_tip is strictly outside the resolved bubble rect before computing angle
    tail_tip = _ensure_external_tip(rect, tail_tip, local_bounds)

    shape = page.new_shape()
    cx, cy = (rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2
    rx, ry = rect.width / 2, rect.height / 2
    angle = math.atan2(tail_tip[1] - cy, tail_tip[0] - cx)

    if kind == "dialog":
        half_gap, steps = 0.18, 64
        start_a = angle + half_gap
        span = 2 * math.pi - 2 * half_gap
        pts = [
            pymupdf.Point(cx + rx * math.cos(start_a + (span * i) / steps),
                          cy + ry * math.sin(start_a + (span * i) / steps))
            for i in range(steps + 1)
        ]
        pts.append(pymupdf.Point(tail_tip))
        shape.draw_polyline(pts)
        shape.finish(color=(0, 0, 0), fill=(1, 1, 1), width=1.6, closePath=True)

    elif kind == "thought":
        num_puffs = 14
        puff_r = max(rect.width, rect.height) * 0.13
        ring_rx, ring_ry = rx - puff_r * 0.45, ry - puff_r * 0.45
        puffs = [
            pymupdf.Point(cx + ring_rx * math.cos((2 * math.pi * i) / num_puffs),
                          cy + ring_ry * math.sin((2 * math.pi * i) / num_puffs))
            for i in range(num_puffs)
        ]
        for pt in puffs:
            shape.draw_circle(pt, puff_r)
        shape.finish(color=(0, 0, 0), fill=(1, 1, 1), width=2.4)

        for pt in puffs:
            shape.draw_circle(pt, puff_r - 1.3)
        shape.draw_oval(pymupdf.Rect(cx - ring_rx, cy - ring_ry, cx + ring_rx, cy + ring_ry))
        shape.finish(color=None, fill=(1, 1, 1))

        cos_a, sin_a = math.cos(angle), math.sin(angle)
        outer_edge = math.hypot(ring_rx * cos_a, ring_ry * sin_a) + puff_r
        tip_dist = math.hypot(tail_tip[0] - cx, tail_tip[1] - cy)
        gap = max(tip_dist - outer_edge, 16.0)
        for frac, radius in [(0.22, 5.0), (0.55, 3.5), (0.88, 2.0)]:
            d = outer_edge + gap * frac
            shape.draw_circle(pymupdf.Point(cx + d * cos_a, cy + d * sin_a), radius)
        shape.finish(color=(0, 0, 0), fill=(1, 1, 1), width=1.4)

    shape.commit()

    pad_x, pad_y = rect.width * 0.14, rect.height * 0.14
    text_rect = pymupdf.Rect(rect.x0 + pad_x, rect.y0 + pad_y, rect.x1 - pad_x, rect.y1 - pad_y)
    cur_size = fontsize
    while cur_size >= 6.5:
        rc = page.insert_textbox(
            text_rect, wrapped, fontname=fontname, fontsize=cur_size,
            align=pymupdf.TEXT_ALIGN_CENTER, color=(0, 0, 0)
        )
        if rc >= 0:
            break
        cur_size -= 0.5

    if kind == "thought":
        puff_pad = max(rect.width, rect.height) * 0.08
        return rect + (-puff_pad, -puff_pad, puff_pad, puff_pad)
    return rect


def render_clipped_panel(target_page, panel_rect, image_path, items,
                         font_path, bold_font_path, border_width=2.5, bg_fill=(0.94, 0.96, 1.0)):
    """
    Renders a background image (or tinted fill) plus narrator captions, auto-sized
    dialog/thought bubbles with collision avoidance, starburst SFX, and curved-path
    outlined SFX—all hard-clipped to `panel_rect`.
    """
    w, h = panel_rect.width, panel_rect.height
    local_bounds = pymupdf.Rect(0, 0, w, h)
    comic_font = pymupdf.Font(fontfile=font_path)
    comic_bold = pymupdf.Font(fontfile=bold_font_path)

    panel_doc = pymupdf.open()
    p_page = panel_doc.new_page(width=w, height=h)
    p_page.insert_font(fontname="comic", fontfile=font_path)
    p_page.insert_font(fontname="comicbd", fontfile=bold_font_path)

    if image_path:
        p_page.insert_image(local_bounds, filename=image_path, keep_proportion=False)
    elif bg_fill is not None:
        bg = p_page.new_shape()
        bg.draw_rect(local_bounds)
        bg.finish(color=None, fill=bg_fill)
        bg.commit()

    def to_local(pt):
        x, y = pt
        if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
            return (x * w, y * h)
        return (x, y)

    placed_rects = []
    for item in items:
        itype = item.get("type", "dialog")

        if itype == "narrator":
            r = _draw_narrator_box(
                page=p_page,
                text=item["text"],
                local_bounds=local_bounds,
                font=comic_font,
                fontname="comic",
                fontsize=item.get("fontsize", 10.0),
                corner=item.get("corner", "top-left"),
                max_chars=item.get("max_chars", 36),
                fill=item.get("fill", (1.0, 0.96, 0.72)),
                placed_rects=placed_rects,
            )
            placed_rects.append(r)

        elif itype in ("dialog", "thought"):
            r = _draw_bubble_on_page(
                page=p_page,
                text=item["text"],
                tail_tip=to_local(item["tail_tip"]),
                local_bounds=local_bounds,
                font=comic_font,
                fontname="comic",
                fontsize=item.get("fontsize", 10.5),
                kind=itype,
                direction=item.get("direction", "above"),
                tail_length=item.get("tail_length", 30.0),
                max_chars=item.get("max_chars", 24),
                allow_edge_bleed=item.get("allow_edge_bleed", False),
                placed_rects=placed_rects,
            )
            placed_rects.append(r)

        elif itype == "sfx_burst":
            r = _draw_sfx_burst(
                page=p_page,
                center=to_local(item["center"]),
                rx=item.get("rx", 75.0),
                ry=item.get("ry", 42.0),
                text=item["text"],
                font=comic_bold,
                spikes=item.get("spikes", 14),
                angle_deg=item.get("angle_deg", -10.0),
                fontname="comicbd",
                fontsize=item.get("fontsize", 22),
                fill=item.get("fill", (1.0, 0.9, 0.15)),
                text_color=item.get("text_color", (0.85, 0.1, 0.1)),
            )
            placed_rects.append(r)


        elif itype == "sfx_path":
            r = _draw_path_sfx(
                page=p_page,
                text=item["text"],
                start_pt=to_local(item["start_pt"]),
                end_pt=to_local(item["end_pt"]),
                font=comic_bold,
                fontname="comicbd",
                fontsize_start=item.get("fontsize_start", 28),
                fontsize_end=item.get("fontsize_end", 16),
                arc_height=item.get("arc_height", -30.0),
                fill_color=item.get("fill_color", (1.0, 0.88, 0.12)),
                outline_color=item.get("outline_color", (0, 0, 0)),
            )
            placed_rects.append(r)

    target_page.show_pdf_page(panel_rect, panel_doc, 0)
    panel_doc.close()

    border = target_page.new_shape()
    border.draw_rect(panel_rect)
    border.finish(color=(0, 0, 0), fill=None, width=border_width)
    border.commit()


# --- Complete Two-Panel Comic Page Demo ---
if __name__ == "__main__":
    doc = pymupdf.open()
    page = doc.new_page(width=477, height=738)

    font_reg = r"C:\Windows\Fonts\comic.ttf"
    font_bold = r"C:\Windows\Fonts\comicbd.ttf"

    # Panel 1: Narrator Box + Two Colliding Bubbles + Curved-Path Outlined SFX ("WHOOSH!")
    panel1 = pymupdf.Rect(24, 24, 453, 365)
    render_clipped_panel(
        target_page=page,
        panel_rect=panel1,
        image_path=None,
        bg_fill=(0.93, 0.96, 1.0),
        font_path=font_reg,
        bold_font_path=font_bold,
        items=[
            {
                "type": "narrator",
                "text": "MEANWHILE, ABOVE THE ROOFTOPS OF BOCA RATON...",
                "corner": "top-left",
            },
            {
                "type": "dialog",
                "text": "Watch out! It's coming right over the ledge!",
                "tail_tip": (0.32, 0.62),
                "direction": "above",
            },
            {
                "type": "thought",
                "text": "Even with two speakers close together, my thought cloud shifts clear!",
                "tail_tip": (0.44, 0.66),
                "direction": "above",
            },
            {
                "type": "sfx_path",
                "text": "WHOOSH!",
                "start_pt": (0.12, 0.86),
                "end_pt": (0.86, 0.78),
                "arc_height": -28.0,
                "fontsize_start": 30,
                "fontsize_end": 16,
                "fill_color": (0.25, 0.85, 1.0),
            },
        ],
    )

    # Panel 2: Action Starburst SFX ("KRAK-THOOM!") + Bubble with tail pointing opposite (up-left)
    panel2 = pymupdf.Rect(24, 381, 453, 714)
    render_clipped_panel(
        target_page=page,
        panel_rect=panel2,
        image_path=None,
        bg_fill=(1.0, 0.95, 0.92),
        font_path=font_reg,
        bold_font_path=font_bold,
        items=[
            {
                "type": "sfx_burst",
                "text": "KRAK-THOOM!",
                "center": (0.34, 0.42),
                "rx": 105,
                "ry": 52,
                "spikes": 16,
                "angle_deg": -8,
                "fontsize": 20,
            },
            {
                "type": "dialog",
                "text": "Every single shape, bubble, and SFX curve is pure vector PDF!",
                "tail_tip": (0.64, 0.58),
                "direction": "below",
                "tail_length": 28.0,
            },
        ],
    )

    doc.save("comic_full_demo.pdf")
    page.get_pixmap(dpi=150).save("comic_full_demo.png")
