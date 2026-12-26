"""Composes ONE panel - artwork, dialogue, narrator boxes, sound effects - into its own PDF.

The unit of work is a panel, not a sheet. This renders one panel, so its notes, its preview and its
verdicts are about that panel alone; `render_comic_page` then only places the finished panels. Each
panel PDF is bigger than the space it will occupy on the page: it carries the whole drawing, and the
frame is its page box, so bubbles are trimmed by the frame for free and the art can be slid or zoomed
inside the frame by editing numbers rather than re-drawing.
"""
import os

import fitz  # PyMuPDF
from smolagents import tool

from .discoveries import discoveries_for, panel_tokens
from .manifest_edit import _load, _save
from .render_comic_page import (_bold_sibling, _draw_panel_art, _silent, compose_lettering, HOUSE_FONT,
                                lettering_limit_for, panel_geometry, panel_pdf_path, panel_stamp)

MAX_PREVIEW_PX = 2400  # one PNG pixel per art pixel, unless that would be absurd


@tool
def render_comic_panel(
    page_num: int = 1,
    panel_num: int = 1,
    manifest_path: str = "comic_manifest.json",
    font_path: str = HOUSE_FONT,
    show_bleed: bool = False,
) -> str:
    """
    Works ONE panel to completion: places its artwork and draws all of its lettering - speech,
    thought, whisper, shout, narrator boxes and sound effects - into `pages/page_XX_panel_YY.pdf`
    plus a full-resolution preview PNG. Nothing on the page is rendered, and nothing about the other
    panels is reported.

    The panel PDF is its own little paste-up: MediaBox = the whole drawing at its own pixel scale,
    CropBox = the frame, and the lettering nested into the frame as vectors. So the frame IS the clip
    (a bubble may hang over the edge exactly like real lettering, and only its words are held
    inside), the panel is always larger than the space it fills on the page, and the page render
    scales it down at the end. Where a panel lands and how big it prints is `pdf_rect`; what part of
    the drawing shows in the frame is `frame_win_pct` (or `frame_zoom`), and editing those moves the
    art under the lettering without touching either.

    Everything you would judge is written back into the panel's manifest entry: each element's
    `placed_pct`, the panel's `lettering_frac` / `dialogue_need`, its `panel_pdf` and `panel_stamp`
    (which the page render uses to tell that the panel was edited afterwards), and the geometry
    (`work_px`, `frame_win_pct`, `bleed_pct`). The verdicts are the way to fix what looks wrong:
    `split` means the words are worth another panel, `redraw` means the drawing is in the way - both
    say what to change. Nothing is fixed by editing code.

    Args:
        page_num: Page number the panel belongs to (0 = cover).
        panel_num: Which panel of the page to render. ONE panel at a time - finish it before moving on.
        manifest_path: Path to comic_manifest.json.
        font_path: Path to TTF comic font (falls back to Helvetica if missing).
        show_bleed: Preview the whole drawing with the frame ruled in red, to decide how to slide it.
    """
    if not os.path.exists(manifest_path):
        return f"Error: {manifest_path} not found."
    manifest = _load(manifest_path)
    page_data = manifest.get("pages", {}).get(str(page_num))
    if not page_data:
        return f"Error: Page {page_num} not found in manifest."
    pinfo = page_data.get("panels", {}).get(str(panel_num))
    if not pinfo:
        return f"Error: Panel {panel_num} not found on page {page_num}."

    px0, py0, px1, py1 = pinfo["pdf_rect"]
    final = fitz.Rect(px0, py0, px1, py1)
    geo = panel_geometry(pinfo, final)
    canvas, crop = geo["canvas"], geo["crop"]
    if crop.width < 2 or crop.height < 2:
        return (f"Error: panel {panel_num}'s frame window is empty - check `frame_win_pct` "
                f"({pinfo.get('frame_win_pct')}) against the drawing size {tuple(int(v) for v in canvas)}")
    if abs(crop.width / crop.height - final.width / final.height) > 0.01:
        return (f"Error: panel {panel_num}'s frame window is {crop.width:.0f}x{crop.height:.0f} "
                f"({crop.width / crop.height:.2f}:1) but `pdf_rect` is "
                f"{final.width:.0f}x{final.height:.0f} ({final.width / final.height:.2f}:1). Make one "
                "match the other or the panel is stretched when it is placed.")

    use_custom_font = os.path.exists(font_path)
    font_name = "comic" if use_custom_font else "helv"
    active_font_path = font_path if use_custom_font else None
    display = _bold_sibling(active_font_path)
    notes: list[str] = []

    letter = fitz.open()
    doc = fitz.open()
    try:
        # 1. The lettering, in final points, so the type on the page is exactly the size it prints at.
        lpage = letter.new_page(width=final.width, height=final.height)
        notes.extend(compose_lettering(lpage, pinfo, final.width, final.height, font_name,
                                       active_font_path, display,
                                       lettering_limit_for(page_data, manifest), geo))

        # 2. The paste-up: the drawing at its own scale, the frame as the page box, lettering nested
        #    into the frame so it rides along with the art when the page render scales it down.
        page = doc.new_page(width=canvas.width, height=canvas.height)
        notes.extend(_draw_panel_art(page, pinfo, canvas, panel_num, window=crop))
        page.show_pdf_page(crop, letter, 0)

        bleed = 1.0 - (crop.width * crop.height) / float(canvas.width * canvas.height)
        bleed = max(bleed, 0.0)
        pinfo["work_px"] = [int(canvas.width), int(canvas.height)]
        pinfo["frame_win_pct"] = [round(crop.x0 / canvas.width * 100, 2), round(crop.y0 / canvas.height * 100, 2),
                                  round(crop.x1 / canvas.width * 100, 2), round(crop.y1 / canvas.height * 100, 2)]
        pinfo["bleed_pct"] = round(bleed * 100, 1)
        if bleed < 0.04:
            notes.append("the drawing is barely bigger than the frame, so there is no bleed to slide "
                         "into - draw the panel at its recommended_px (frame_px plus bleed) so a pose "
                         "can be repositioned later without a re-draw")

        pdf = panel_pdf_path(page_num, panel_num)
        os.makedirs(os.path.dirname(pdf), exist_ok=True)
        pinfo["panel_pdf"] = pdf
        pinfo["panel_stamp"] = panel_stamp(pinfo)

        # Previews are rastered before the cropbox goes on, while the page is still the whole drawing:
        # after it, the page's own origin moves to the frame's corner and a clip given in the drawing's
        # coordinates would grab the wrong part of the picture (or, for a frame near an edge, nothing).
        # Draw at the drawing's own scale when that keeps the preview reasonable, and never ask MuPDF
        # for a raster whose longer side exceeds MAX_PREVIEW_PX: a panel whose frame is a sliver of a
        # tall canvas needs a huge scale to reach native size, and the rasteriser refuses the request
        # outright rather than shrinking it.
        if crop.width <= 0 or crop.height <= 0 or crop.is_empty:
            crop = fitz.Rect(0, 0, canvas.width, canvas.height)
            notes.append("the frame window landed outside the drawing, so the preview shows the whole "
                         "drawing - frame_win_pct is wrong for this panel's work_px")
        zoom = min(canvas.width / max(crop.width, 1e-6),
                   MAX_PREVIEW_PX / max(crop.width, 1e-6), MAX_PREVIEW_PX / max(crop.height, 1e-6))
        if show_bleed:  # the whole drawing with the frame ruled in, to decide where to put the frame
            tmp = fitz.open()
            try:
                tpage = tmp.new_page(width=canvas.width, height=canvas.height)
                tpage.show_pdf_page(fitz.Rect(0, 0, canvas.width, canvas.height), doc, 0, clip=canvas)
                tpage.draw_rect(crop, color=(0.85, 0.1, 0.1), width=2.0)
                # The whole drawing, so `zoom` (which sizes the FRAME to a readable preview) is the
                # wrong number here: a frame that is a sliver of a tall canvas would scale the entire
                # picture by the same factor and hand MuPDF a raster of a few gigapixels. The drawing
                # at its own pixels, shrunk only when that is more than the cap allows.
                full = min(1.0, MAX_PREVIEW_PX / max(canvas.width, canvas.height))
                tpage.get_pixmap(matrix=fitz.Matrix(full, full)).save(pdf.replace(".pdf", "_bleed.png"))
            finally:
                tmp.close()
            preview = pdf.replace(".pdf", "_bleed.png")
        else:
            page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=crop).save(pdf.replace(".pdf",
                                                                                        "_preview.png"))
            preview = pdf.replace(".pdf", "_preview.png")
        page.set_cropbox(crop)  # placing this page places the frame, and clips to it
        doc.save(pdf)
    finally:
        letter.close()
        doc.close()

    _save(manifest_path, manifest)
    scale = final.width / crop.width
    verdicts = {k: pinfo[k] for k in ("split", "redraw") if pinfo.get(k)}
    silent = _silent(pinfo)
    clean = not verdicts and not silent
    status = (f"Rendered {pdf} and {preview}. Frame {crop.width:.0f}x{crop.height:.0f} of a "
              f"{canvas.width:.0f}x{canvas.height:.0f} drawing ({pinfo['bleed_pct']}% bleed), printed at "
              f"{final.width:.0f}x{final.height:.0f} pt (x{scale:.2f}). Lettering covers "
              f"{round(pinfo.get('lettering_frac', 0) * 100)}% of the panel."
              + (f" NOT LETTERED. {silent.strip()} Turn this panel's `lines` into `elements` and render "
                 f"it again - a panel is not finished until its words are on it." if silent else
                 (" Verdicts: " + "; ".join(f"{k}: {v.get('reason')}" for k, v in verdicts.items())
                  if verdicts else
                  " No verdicts - this panel is lettered clean, so it is finished. Nothing below asks "
                  "for a change: do not re-render to chase a note, go to the next panel.")))
    if notes:
        # Two kinds of sentence come out of the lettering and an agent cannot tell them apart unless the
        # tool says which is which. When the panel failed, these are things to fix while re-rendering
        # anyway. When it passed, they are how the solver got there - true, worth a look some other day,
        # and never a reason to render the panel again. The failure this prevents is an agent spending
        # twenty renders trying to silence a sentence that was never asking to be.
        status += (" NOTES, fix these while you re-render: " if not clean else
                   " NOTES, no action needed (worth a look only if you re-render for another reason): ")
        status += " | ".join(f"Panel {panel_num}: {n}" for n in notes)
    # Whatever the pipeline already knows about a panel like this one, printed where it will be read.
    status += discoveries_for("letterer", panel_tokens(pinfo))
    return status


if __name__ == "__main__":
    import sys

    print(render_comic_panel(int(sys.argv[1]) if len(sys.argv) > 1 else 1,
                             int(sys.argv[2]) if len(sys.argv) > 2 else 1))
