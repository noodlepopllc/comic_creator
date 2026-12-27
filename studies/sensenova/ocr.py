"""Read the text a render actually contains - ticket 1a78f86122, objective half of R1.

    python files/tmp/sens_ocr.py files/tmp/sens_feas/A1_p03_panel_02_s42.png
    python files/tmp/sens_ocr.py <png> --expect "PING-KLIK|No. Not now."

Boxes are printed in pixels and in percent of the panel, which is what the CSV's region and
border fields are judged from. With --expect, each authored string is matched to the closest
detected string by ratio, so a render either says the words or does not.
"""
import argparse
import difflib
import json
from pathlib import Path

from PIL import Image
from rapidocr_onnxruntime import RapidOCR

ap = argparse.ArgumentParser()
ap.add_argument("image")
ap.add_argument("--expect", default="", help="authored strings separated by |")
ap.add_argument("--scale", type=int, default=2, help="upscale before OCR; small caps need it")
a = ap.parse_args()

img = Image.open(a.image).convert("RGB")
w, h = img.size
if a.scale != 1:
    img = img.resize((w * a.scale, h * a.scale), Image.LANCZOS)

result, _ = RapidOCR()(img if a.scale != 1 else __import__("numpy").asarray(img))
dets = []
for poly, text, conf in (result or []):
    xs = [p[0] / a.scale for p in poly]
    ys = [p[1] / a.scale for p in poly]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    dets.append({"text": text, "conf": round(float(conf), 3),
                 "px": [round(x0), round(y0), round(x1), round(y1)],
                 "pct": [round(x0 / w * 100, 1), round(y0 / h * 100, 1),
                          round(x1 / w * 100, 1), round(y1 / h * 100, 1)],
                 "height_px": round(y1 - y0, 1),
                 "height_mm_at_220ppi": round((y1 - y0) / 220 * 25.4, 2)})

print("%s  %dx%d px, %d text region(s)" % (a.image, w, h, len(dets)))
for d in dets:
    print("  %-34s conf %.2f  box%% %s  h %.0f px = %.2f mm print"
          % (d["text"][:34], d["conf"], d["pct"], d["height_px"], d["height_mm_at_220ppi"]))

for want in [t.strip() for t in a.expect.split("|") if t.strip()]:
    best = max(dets, key=lambda d: difflib.SequenceMatcher(None, want.lower(), d["text"].lower()).ratio()) if dets else None
    if best is None:
        print("EXPECTED %-28s NOT FOUND (no text at all)" % repr(want))
        continue
    ratio = difflib.SequenceMatcher(None, want.lower(), best["text"].lower()).ratio()
    exact = want.lower().replace(" ", "") == best["text"].lower().replace(" ", "")
    print("EXPECTED %-28s -> got %-24s ratio %.2f %s"
          % (repr(want), repr(best["text"]), ratio, "EXACT" if exact else "WRONG"))

Path(a.image).with_suffix(".ocr.json").write_text(json.dumps({"size": [w, h], "dets": dets}, indent=1), encoding="utf-8")
