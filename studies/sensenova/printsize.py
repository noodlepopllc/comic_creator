"""What a letter is, in millimetres, on the printed page - migration step S9.

    python studies/sensenova/printsize.py --pages 2,3

The scorer used to divide letter pixels by the panel's print inches, which is right only if the
drawing reaches the page whole. It does not. The pipeline deliberately draws each panel bigger
than its frame so the illustrator can choose a window out of it, and the assembler places that
whole oversized drawing and clips it to the frame. So the strip of the drawing that becomes the
panel is a fraction of the canvas, and the millimetres a reader sees come from THAT:

    mm = pixels x (frame-inches / window-pixels) x 25.4     window = source x frame_win_pct

Measuring the page PDF instead of the panel manifest is what keeps this honest: the PDF states,
for every placed image, the source resolution and the rectangle it lands in, so the effective
PPI is arithmetic rather than an assumption about how the frame window was chosen. A panel drawn
at 310 ppi by the manifest's numbers prints at 237 ppi once the crop is applied - 24% smaller
type than the manifest implies, which is the difference between meeting a 2 mm legibility floor
and missing it.
"""
import argparse
import csv
import sys
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studies" / "sensenova"))

RESULTS = Path(__file__).resolve().parent / "results"
MIN_PRINT_MM = 2.0  # the legibility floor requirement R2 measures against


def placed_images(issue: str, page: int) -> list[dict]:
    """Every image on an assembled page: what it was drawn at, and where it lands in inches."""
    pdf = ROOT / issue / "pages" / ("page_%02d.pdf" % page)
    if not pdf.is_file():
        raise SystemExit("no assembled page at %s - run render_comic_page(%d) first" % (pdf, page))
    doc = fitz.open(pdf)
    out = []
    for info in doc[0].get_image_info(xrefs=True):
        x0, y0, x1, y1 = info["bbox"]
        w_in, h_in = (x1 - x0) / 72.0, (y1 - y0) / 72.0
        if not w_in or not h_in:
            continue
        out.append({"src_w": info["width"], "src_h": info["height"], "x": x0, "y": y0,
                    "in_w": round(w_in, 3), "in_h": round(h_in, 3),
                    "ppi": round(info["width"] / w_in, 1)})
    doc.close()
    # reading order: top to bottom, then left to right
    return sorted(out, key=lambda i: (round(i["y"] / 40), i["x"]))


def letters_in_mm(png: Path, ppi: float) -> list[float]:
    """Cap heights of the drawn lettering, at the resolution the page actually prints at."""
    import shape as S
    from PIL import Image

    h_px = Image.open(png).size[1]
    out = []
    for o in S.objects(str(png)):
        for d in o.get("dets", [o]):
            p = d.get("pct") or o["pct"]
            frac = (p[3] - p[1]) / 100.0
            if frac > 0.004:
                out.append(round(frac * h_px / ppi * 25.4, 2))
    return sorted(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", default="Sand_Of_Broken_Skies")
    ap.add_argument("--pages", default="2,3", help="assembled pages to measure")
    ap.add_argument("--arm", default="A9", help="which renders the panels came from")
    a = ap.parse_args()

    meas = list(csv.DictReader(open(ROOT / "studies/sensenova/results/measurement.csv", encoding="utf-8")))
    out = []
    print("%-8s %-6s %-11s %7s %7s %7s %6s  %s" % ("page", "panel", "src px", "print in",
                                                   "ppi draw", "ppi print", "min mm", "verdict"))
    for page in [int(p) for p in a.pages.split(",")]:
        for k, im in enumerate(placed_images(a.issue, page), start=1):
            row = next((r for r in meas if r["page"] == str(page) and r["panel"] == str(k)
                        and r["arm"].startswith(a.arm)
                        and abs(int(r["width"]) - im["src_w"]) <= 64), None)
            if not row or not Path(row["output"]).is_file():
                print("%-8s %-6s %-11s %7s %7s %7s %6s  %s"
                      % (page, k, "%dx%d" % (im["src_w"], im["src_h"]), "%.2f" % im["in_w"],
                         "-", "-", "-", "no render on record"))
                continue
            mms = letters_in_mm(Path(row["output"]), im["ppi"])
            draw_ppi = int(row["width"]) / float(row["print_in"].split(",")[0]) if row.get("print_in") else 0
            smallest = min(mms) if mms else 0
            verdict = ("wordless panel" if not mms else
                       "meets %.1f mm" % MIN_PRINT_MM if smallest >= MIN_PRINT_MM else
                       "UNDER %.1f mm" % MIN_PRINT_MM)
            print("%-8s %-6s %-11s %7s %7s %7s %6s  %s"
                  % (page, k, "%dx%d" % (im["src_w"], im["src_h"]), "%.2fx%.2f" % (im["in_w"], im["in_h"]),
                     draw_ppi, im["ppi"], ("%.2f" % smallest) if mms else "-", verdict))
            out.append({"page": page, "panel": k, "arm": row["arm"], "seed": row["seed"],
                        "src_px": "%dx%d" % (im["src_w"], im["src_h"]), "print_in": "%.3f,%.3f" % (im["in_w"], im["in_h"]),
                        "ppi_as_manifest": round(draw_ppi, 1), "ppi_on_page": im["ppi"],
                        "cap_height_mm_print": ";".join(str(m) for m in mms),
                        "min_cap_mm": smallest, "meets_floor": "yes" if not mms or smallest >= MIN_PRINT_MM else "no",
                        "output": row["output"]})
    RESULTS.mkdir(parents=True, exist_ok=True)
    with (RESULTS / "printsize.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()) if out else ["page"], lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    under = [o for o in out if o["meets_floor"] == "no"]
    print("\n%d panel(s) measured, %d under the %.1f mm floor; written to results/printsize.csv"
          % (len(out), len(under), MIN_PRINT_MM))


if __name__ == "__main__":
    main()
