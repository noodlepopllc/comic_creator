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
import json
import sys
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studies" / "sensenova"))

RESULTS = Path(__file__).resolve().parent / "results"
MIN_PRINT_MM = 2.0  # the legibility floor requirement R2 measures against


def placed_images(issue: str, page: int) -> tuple[list[dict], list[dict]]:
    """An assembled page, read as what prints: each panel's own image bytes, plus any vector type.

    The bytes come out of the PDF rather than off a path, because a path is a guess. Joining panels
    to renders by page/panel/width measured a render from a different take that was never promoted,
    and reported lettering 1.25 mm tall in a panel whose art has no lettering in it at all.

    The vector spans come with them because both kinds of type are on the page at once during the
    migration: a panel whose pixels hold no words is only wordless if the page also draws no text
    over it. Half the book is still Klein art with the deleted lettering engine's bubbles on it, and
    reading only the pixels called those pages silent.
    """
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
                    "x1": x1, "y1": y1, "in_w": round(w_in, 3), "in_h": round(h_in, 3),
                    "ppi": round(info["width"] / w_in, 1),
                    "bytes": doc.extract_image(info["xref"])["image"]})
    spans = [{"text": s["text"], "h_pt": (s["bbox"][3] - s["bbox"][1]),
              "cx": (s["bbox"][0] + s["bbox"][2]) / 2.0, "cy": (s["bbox"][1] + s["bbox"][3]) / 2.0}
             for b in doc[0].get_text("dict")["blocks"] if b["type"] == 0
             for l in b["lines"] for s in l["spans"] if s["text"].strip()]
    doc.close()
    # reading order: top to bottom, then left to right
    return sorted(out, key=lambda i: (round(i["y"] / 40), i["x"])), spans


def measure(im: dict, tmp: Path) -> tuple[list[float], list[str]]:
    """The lettering inside one placed image: its heights in print mm, and the words it says."""
    import shape as S
    from PIL import Image

    tmp.write_bytes(im["bytes"])
    h_px = Image.open(tmp).size[1]
    mms, texts = [], []
    for o in S.objects(str(tmp)):
        if o.get("joined"):
            texts.append(o["joined"])
        for d in o.get("dets", [o]):
            p = d.get("pct") or o["pct"]
            frac = (p[3] - p[1]) / 100.0
            if frac > 0.004:
                mms.append(round(frac * h_px / im["ppi"] * 25.4, 2))
    tmp.unlink(missing_ok=True)
    return sorted(mms), texts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", default="Sand_Of_Broken_Skies")
    ap.add_argument("--pages", default="2,3", help="assembled pages to measure")
    a = ap.parse_args()

    man = json.load(open(ROOT / a.issue / "comic_manifest.json", encoding="utf-8"))
    tmp = RESULTS / "_placed.jpg"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    out = []
    print("%-6s %-6s %-11s %-9s %9s %10s %8s  %s" % ("page", "panel", "src px", "print in",
                                                     "ppi on page", "min mm", "words", "verdict"))
    for page in [int(p) for p in a.pages.split(",")]:
        images, spans = placed_images(a.issue, page)
        for k, im in enumerate(images, start=1):
            mms, words = measure(im, tmp)
            inside = [s for s in spans if im["x"] <= s["cx"] <= im["x1"] and im["y"] <= s["cy"] <= im["y1"]]
            vmms = [round(s["h_pt"] / 72.0 * 25.4, 2) for s in inside]
            panel = ((man.get("pages", {}).get(str(page), {}).get("panels", {}) or {}).get(str(k)) or {})
            asked = sum(len(((l.get("text") or "").split())) for l in (panel.get("lines") or []))
            all_mm = mms + vmms
            smallest = min(all_mm) if all_mm else 0
            kind = ("baked+vector" if mms and vmms else "baked" if mms else
                    "vector only" if vmms else "none")
            verdict = ("wordless panel" if not all_mm else
                       "vector type: old pipeline" if kind == "vector only" else
                       "meets %.1f mm" % MIN_PRINT_MM if smallest >= MIN_PRINT_MM else
                       "UNDER %.1f mm" % MIN_PRINT_MM)
            print("%-6s %-6s %-11s %-9s %9s %8s %8s %-13s %s"
                  % (page, k, "%dx%d" % (im["src_w"], im["src_h"]),
                     "%.2fx%.2f" % (im["in_w"], im["in_h"]), im["ppi"],
                     ("%.2f" % smallest) if all_mm else "-",
                     "%d/%d" % (len(mms) + len(vmms), asked), kind, verdict))
            out.append({"page": page, "panel": k, "src_px": "%dx%d" % (im["src_w"], im["src_h"]),
                        "print_in": "%.3f,%.3f" % (im["in_w"], im["in_h"]), "ppi_on_page": im["ppi"],
                        "baked_line_box_mm": ";".join(str(m) for m in mms),
                        "vector_line_box_mm": ";".join(str(m) for m in vmms),
                        "min_line_box_mm": smallest, "kind": kind,
                        "meets_floor": "yes" if not all_mm or smallest >= MIN_PRINT_MM else "no",
                        "type_on_page": len(all_mm), "words_asked": asked,
                        "drawn_text": " | ".join(words + [s["text"] for s in inside])[:300],
                        "final_image": panel.get("final_image", "")})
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
