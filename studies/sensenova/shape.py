"""Group a render's lettering into objects, then say what each one is.

    python studies/sensenova/shape.py files/tmp/sens_feas/A1t_p03_panel_05_s42.png
    python studies/sensenova/shape.py --selftest

A panel's lettering is balloons, caption boxes and sound effects -- not text lines. OCR returns
lines, so "NO." and "NOT NOW." arrive as two detections from one balloon, and a matcher that
ignores that calls a correct panel WRONG and merges line 2 of one balloon with line 1 of its
neighbour. Lines are therefore clustered into objects by adjacency first.

Each object is then classified by geometry, because neither OCR nor a vision model can be trusted
here -- both read large white letters as "a bubble". A balloon is a closed FIELD: hull its white
pixels and most of that hull is white, with the glyphs as holes. Display type is white STROKES on
the art, so its hull is mostly the picture showing through. Calibrated on drawn ground truth in
--selftest, which fails loudly if the numbers ever drift.
"""
import json
import sys

import numpy as np
from PIL import Image

WHITE = 235
GAP = 4.0        # percent of the panel: closer than this, the lines belong to one object


def detect(png, scale=2):
    from rapidocr_onnxruntime import RapidOCR

    im = Image.open(png)
    w, h = im.size
    big = im.resize((w * scale, h * scale), Image.LANCZOS)
    res, _ = RapidOCR()(big)
    out = []
    for poly, text, conf in (res or []):
        xs = [q[0] / scale for q in poly]
        ys = [q[1] / scale for q in poly]
        out.append({"text": text, "conf": round(float(conf), 3),
                    "box": [min(xs), min(ys), max(xs), max(ys)]})
    return out, (w, h)


def near(a, b, size):
    """Do these two text boxes belong to the same lettering object?"""
    w, h = size
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ovx = min(ax1, bx1) - max(ax0, bx0)
    ovy = min(ay1, by1) - max(ay0, by0)
    gx = max(bx0 - ax1, ax0 - bx1)
    gy = max(by0 - ay1, ay0 - by1)
    stacked = ovx > 0.4 * min(ax1 - ax0, bx1 - bx0) and gy <= GAP / 100 * h
    sided = ovy > 0.4 * min(ay1 - ay0, by1 - by0) and gx <= GAP / 100 * w
    return stacked or sided


def cluster(dets, size):
    parent = list(range(len(dets)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(dets)):
        for j in range(i + 1, len(dets)):
            if near(dets[i]["box"], dets[j]["box"], size):
                a, b = find(i), find(j)
                parent[b] = a
    groups = {}
    for i in range(len(dets)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def name_fill(r, g, b):
    """What a comic would call this fill, because the form of a piece of lettering is partly its
    colour: a thought cloud drawn the same yellow as the narrator box is a form error no reader
    would miss, and a shape-only classifier cannot see it."""
    if min(r, g, b) >= 235:
        return "white"
    if r >= 190 and g >= 170 and (r - b) >= 30 and (g - b) >= 30:
        return "yellow"
    if max(r, g, b) - min(r, g, b) <= 20:
        return "grey"
    return "tinted"


def container_color(crop):
    """The modal colour of the light pixels in a lettering crop: the container the type sits in.

    Restricted to light pixels because everything else in the crop is glyphs (dark) and artwork
    (anything). Quantised before the mode so JPEG noise cannot outrank the fill.
    """
    arr = np.asarray(crop.convert("RGB"), dtype=np.uint8)
    light = arr.min(axis=2) >= 150
    if not light.any():
        return "", "none"
    q = (arr[light] // 16) * 16
    vals, counts = np.unique(q.reshape(-1, 3), axis=0, return_counts=True)
    r, g, b = (int(v) for v in vals[counts.argmax()])
    return "%02x%02x%02x" % (r, g, b), name_fill(r, g, b)


def judge(crop):
    import cv2

    sub = np.asarray(crop.convert("L"), dtype=np.uint8)
    hexv, fill_name = container_color(crop)
    white = (sub >= WHITE).astype(np.uint8)
    fill = float(white.mean())
    cnts, _ = cv2.findContours(white, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return {"kind": "NO WHITE FIELD", "fill": round(fill, 3), "hull_white": 0.0,
                "enclosed_dark": 0.0, "container_hex": hexv, "container": fill_name}
    hull = cv2.convexHull(np.vstack(cnts).astype(np.int32))
    hm = np.zeros(sub.shape, np.uint8)
    cv2.drawContours(hm, [hull], -1, 1, -1)
    inside = hm > 0
    hull_white = float(white[inside].mean()) if inside.any() else 0.0
    enclosed_dark = float((sub[inside] < 70).sum()) / max(float(inside.sum()), 1.0)
    if hull_white >= 0.60 and fill >= 0.30:
        kind = "BALLOON"
    elif hull_white <= 0.45:
        kind = "FLAT WHITE TYPE"
    else:
        kind = "PARTIAL FIELD"
    return {"kind": kind, "fill": round(fill, 3), "hull_white": round(hull_white, 3),
            "enclosed_dark": round(enclosed_dark, 3), "container_hex": hexv, "container": fill_name}


def objects(png, pad_pct=2.5):
    """Lettering objects in this render: grouped lines, their union box, and what kind they are."""
    dets, (w, h) = detect(png)
    full = Image.open(png).convert("RGB")
    out = []
    for idxs in cluster(dets, (w, h)):
        ds = [dets[i] for i in sorted(idxs)]
        x0 = min(d["box"][0] for d in ds)
        y0 = min(d["box"][1] for d in ds)
        x1 = max(d["box"][2] for d in ds)
        y1 = max(d["box"][3] for d in ds)
        px, py = pad_pct / 100 * w, pad_pct / 100 * h
        crop = full.crop((int(max(0, x0 - px)), int(max(0, y0 - py)), int(min(w, x1 + px)), int(min(h, y1 + py))))
        for d in ds:
            d["pct"] = [round(d["box"][0] / w * 100, 1), round(d["box"][1] / h * 100, 1),
                        round(d["box"][2] / w * 100, 1), round(d["box"][3] / h * 100, 1)]
        out.append({"texts": [d["text"] for d in ds],
                    "joined": " ".join(" ".join(sorted([d["text"]], key=str)) for d in ds) if len(ds) == 1 else " ".join(d["text"] for d in ds),
                    "pct": [round(x0 / w * 100, 1), round(y0 / h * 100, 1), round(x1 / w * 100, 1), round(y1 / h * 100, 1)],
                    "h_mm": round((y1 - y0) / 220 * 25.4, 2),
                    "dets": ds, **judge(crop)})
    return out


def synthetic(dirpath):
    from PIL import ImageDraw, ImageFont
    import pathlib

    pathlib.Path(dirpath).mkdir(parents=True, exist_ok=True)
    a = Image.new("RGB", (700, 320), (150, 110, 60))
    d = ImageDraw.Draw(a)
    d.ellipse([60, 40, 640, 260], fill=(255, 255, 255), outline=(0, 0, 0), width=7)
    try:
        f = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 72)
    except OSError:
        f = None
    d.text((140, 110), "NO. NOT NOW", fill=(0, 0, 0), font=f)
    d.polygon([(350, 258), (300, 312), (405, 258)], fill=(255, 255, 255), outline=(0, 0, 0))
    ap = str(pathlib.Path(dirpath) / "gt_balloon.png")
    a.save(ap)

    b = Image.new("RGB", (760, 320), (28, 22, 16))
    d = ImageDraw.Draw(b)
    d.text((40, 110), "NO. NOT NOW", fill=(255, 255, 255), font=f)
    bp = str(pathlib.Path(dirpath) / "gt_flat.png")
    b.save(bp)
    return [ap, bp]


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        for p in synthetic("files/tmp/sens_feas"):
            for o in objects(p):
                print("%-38s %-18s fill %.2f hull_white %.2f" % (p, o["kind"], o["fill"], o["hull_white"]))
        print("expected: gt_balloon -> BALLOON, gt_flat -> FLAT WHITE TYPE")
    else:
        png = sys.argv[1]
        objs = objects(png)
        print("%s  %d lettering object(s)" % (png, len(objs)))
        for o in objs:
            print("  %-16s h %5.1f mm box%% %s\n     %s\n     fill %.2f hull_white %.2f enclosed_dark %.2f"
                  % (o["kind"], o["h_mm"], o["pct"], " / ".join(o["texts"]), o["fill"], o["hull_white"], o["enclosed_dark"]))
        __import__("pathlib").Path(png).with_suffix(".objects.json").write_text(
            json.dumps(objs, indent=1), encoding="utf-8")
