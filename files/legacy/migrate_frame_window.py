"""One-off: re-express a page's authored lettering percentages in FRAME space.

Until panels carried their own PDFs, the whole drawing was scaled into the frame, so a percentage of
the drawing and a percentage of the frame were the same number. Now the frame is a window onto the
drawing - the planned `frame_px` of it, with the rest as bleed - so numbers picked by eye against the
drawing have to be moved into the window or they point at the wrong mouth.

Derived fields (`placed_pct`, `used_font_size`) are dropped rather than converted: the next render
re-measures them. Run it once per page, then render the panels.

Usage::

    .\\.venv\\Scripts\\python.exe tools\\migrate_frame_window.py 1 [comic_manifest.json]
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fitz  # PyMuPDF

from tools.render_comic_page import panel_geometry, to_frame_pct, to_frame_pt

POINTS = ("tail_tip_pct", "center_pct", "start_pct", "path_end_pct")
RECTS = ("rect_pct",)


def migrate(manifest_path: str, page_num: int) -> int:
    m = json.load(open(manifest_path, encoding="utf-8"))
    page = m["pages"][str(page_num)]
    n = 0
    for key, pinfo in sorted(page["panels"].items(), key=lambda kv: int(kv[0])):
        final = fitz.Rect(*pinfo["pdf_rect"])
        geo = panel_geometry(pinfo, final)
        if geo["art_px"] is None:
            print(f"panel {key}: no drawing yet, left alone")
            continue
        pinfo["frame_win_pct"] = [round(geo["crop"].x0 / geo["canvas"].width * 100, 2),
                                  round(geo["crop"].y0 / geo["canvas"].height * 100, 2),
                                  round(geo["crop"].x1 / geo["canvas"].width * 100, 2),
                                  round(geo["crop"].y1 / geo["canvas"].height * 100, 2)]
        pinfo.pop("placed_pct", None)
        for el in list(pinfo.get("elements", [])) + list(pinfo.get("bubbles", [])) \
                + list(pinfo.get("captions", [])):
            for k in POINTS:
                if isinstance(el.get(k), (list, tuple)) and len(el[k]) == 2:
                    el[k] = to_frame_pct(geo, list(el[k]) * 2)[:4:2]
                    n += 1
            for k in RECTS:
                if isinstance(el.get(k), (list, tuple)) and len(el[k]) == 4:
                    el[k] = [round(v, 2) for v in to_frame_pct(geo, list(el[k]))]
                    n += 1
            for k in ("placed_pct", "used_font_size"):
                el.pop(k, None)
        print(f"panel {key}: frame window {pinfo['frame_win_pct']} of the drawing, "
              f"{int(geo['crop'].width)}x{int(geo['crop'].height)} of "
              f"{int(geo['canvas'].width)}x{int(geo['canvas'].height)} px")
    json.dump(m, open(manifest_path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    return n


if __name__ == "__main__":
    mf = sys.argv[2] if len(sys.argv) > 2 else "comic_manifest.json"
    print(f"{migrate(mf, int(sys.argv[1]))} values moved into frame space in {mf}")
