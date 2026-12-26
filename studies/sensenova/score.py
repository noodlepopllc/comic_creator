"""Score a rendered panel into measurement.csv - tickets 1a78f86122 / 48ba7246d7.

    python studies/sensenova/score.py --arm A1 --page 3 --panel 2 --seed 42
    python studies/sensenova/score.py --all          # every row that has an output and no score yet

Two independent reads, both recorded on the row rather than in a note:
  OCR   what the pixels literally say, how tall the letters are in print millimetres, and whether
        any lettering touches a panel border. Objective and cheap.
  read  the local vision model answering as an editor, with the authored text in front of it.
        Catches what OCR cannot: wrong beat, unreadable tail direction, floating lettering.
An exact match needs the same letters in the same case; capitalisation drift (Not -> NOT) is
reported as its own result, because in lettering it is a real difference, not a typo.
"""
import argparse
import csv
import difflib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "utils"))
CSV = Path(__file__).resolve().parent / "results" / "measurement.csv"
PRINT_PPI = 220.0

READ_QUESTION = """You are the editor checking whether this generated comic panel can ship as-is, with its lettering already drawn in.
Answer in these labelled lines, briefly:
ART: subject, action and camera in one sentence.
BEAT: does it show the requested beat, or did it drift? say what it actually shows.
TEXT: quote every piece of lettering exactly as drawn, and where it sits (top/middle/bottom, left/centre/right).
LEGIBILITY: is any lettering too small, too low-contrast, cut off by the frame, or overlapping a face?
PLACEMENT: does any speech bubble's tail clearly point at the mouth of whoever is speaking? if not, which bubble is wrong?
FAULTS: the defects that would have to be fixed before print.
"""


def ocr_read(png, scale=2):
    import numpy as np
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR

    im = Image.open(png).convert("RGB")
    w, h = im.size
    big = im.resize((w * scale, h * scale), Image.LANCZOS) if scale != 1 else im
    res, _ = RapidOCR()(big if scale != 1 else np.asarray(im))
    dets = []
    for poly, text, conf in (res or []):
        xs = [q[0] / scale for q in poly]
        ys = [q[1] / scale for q in poly]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        dets.append({"text": text, "conf": round(float(conf), 3),
                     "pct": [round(x0 / w * 100, 1), round(y0 / h * 100, 1), round(x1 / w * 100, 1), round(y1 / h * 100, 1)],
                     "h_mm": round((y1 - y0) / PRINT_PPI * 25.4, 2)})
    return dets


def candidates(dets):
    """Strings a render could be said to contain: each detection, and runs of neighbours.

    Lettering is wrapped, so "NO. NOT NOW." arrives as two detections and the panel is correct
    while a one-box comparison calls it WRONG. Reading order is row band first, then left to right.
    """
    groups = {}
    for d in dets:
        groups.setdefault(d.get("obj", 0), []).append(d)
    out = []
    for g in groups.values():
        ordered = sorted(g, key=lambda d: (round(d["pct"][1] / 8.0), d["pct"][0]))
        seq = [d["text"] for d in ordered]
        out += [(s, 1) for s in seq]
        for i in range(len(seq)):
            for j in range(i + 2, min(i + 5, len(seq) + 1)):
                out.append((" ".join(seq[i:j]), j - i))
    return out


def judge(authored, dets):
    """Verdict per authored string.

    The prompt asks for ALL CAPS, so the target is the uppercase string and case differences are
    not errors - but a render that draws "MY ShIP ALONe." matches case-insensitively and is still
    a lettering defect, so that comes back as glyph-case-drift rather than silently passing.
    """
    cands = candidates(dets)
    out = []
    for want in [t for t in authored.split(" | ") if t.strip()]:
        # Quoted dialogue is authored with its quotation marks; the balloon normally draws the words
        # without them, and that is correct, so enclosing quotes are stripped from both sides.
        target = " ".join(want.split()).upper().strip('"').strip("'").strip()
        best, best_raw, best_r, span = "", "", 0.0, 1
        for text, n in cands:
            cmp_text = " ".join(text.split()).upper().strip('"').strip("'").strip()
            r = difflib.SequenceMatcher(None, target, cmp_text).ratio()
            if r > best_r or (r == best_r and n < span):
                best, best_raw, best_r, span = cmp_text, text.strip().strip('"').strip("'"), r, n
        wrapped = " wrapped%d" % span if span > 1 else ""
        if best_r < 0.45:
            verdict = "MISSING"
        elif best != target:
            verdict = "CLOSE" if best_r >= 0.90 else "WRONG"
        elif best_raw == target:
            verdict = "EXACT"
        elif re.sub(r"\s+", "", best_raw.upper()) == re.sub(r"\s+", "", target):
            verdict = "EXACT(spacing)"
        else:
            verdict = "EXACT(glyph-case-drift)"
        out.append("%s(%r=%.2f%s)" % (verdict, best, best_r, wrapped))
    return " ".join(out)


def face_rects(row):
    """Face boxes in 0-100 % for the panel this row rendered, straight from the issue manifest.

    "The lettering must not sit on a face" cannot be judged from the render alone - the manifest
    says where the faces are, so the check is a rectangle test against them. Empty when the panel
    has no faces or no manifest, and the caller leaves the column blank rather than claiming a
    pass it did not measure.
    """
    issue = row.get("issue") or "Sand_Of_Broken_Skies"
    try:
        man = json.loads((ROOT / issue / "comic_manifest.json").read_text(encoding="utf-8"))
        pan = man["pages"][str(row["page"])]["panels"][str(row["panel"])]
    except Exception:
        return []
    out = []
    for fb in pan.get("face_boxes") or []:
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?",
                                            fb if isinstance(fb, str) else ",".join(map(str, fb)))]
        if len(nums) >= 4:
            out.append(nums[:4])
    return out


def over_faces(dets, faces):
    """Which lettered strings land on a face box."""
    def hit(box, f, pad=1.0):
        return box[0] < f[2] + pad and f[0] - pad < box[2] and box[1] < f[3] + pad and f[1] - pad < box[3]
    return [d["text"] for d in dets if any(hit(d["pct"], f) for f in faces)]


FORM_FILL = {"speech": "white", "thought": "white", "whisper": "white", "shout": "white",
             "caption": "yellow", "narrator": "yellow", "sfx": None, "plain_text": None, "": None}
FORM_ALIASES = {"bubble": "speech", "balloon": "speech", "cap": "caption", "text": "plain_text",
                "sound": "sfx", "sound_effect": "sfx"}


def form_colour(row, objs):
    """Colour coding, per lettering form asked for in this panel.

    A thought cloud drawn the narrator box's yellow is a form error a reader sees at once, and it is
    cheap to prove: the asked form is in asked_forms, the fill of the object that carries the words
    is measured in shape.py. Shapes (puffs, tails) are not judged here - only the palette, which is
    where this study's first form error actually hid.
    """
    asked = (row.get("asked_forms") or "").split(" | ")
    want = (row.get("authored_text") or "").split(" | ")
    out = []
    for kind, text in zip(asked, want):
        kind = FORM_ALIASES.get(kind.strip(), kind.strip())
        expect = FORM_FILL.get(kind)
        if expect is None or not text.strip():
            continue
        target = " ".join(text.split()).upper().strip('"').strip("'")
        best, best_r, best_fill = None, 0.0, "?"
        for o in objs:
            cands = [" ".join(o["texts"])] + list(o["texts"])
            r = max(difflib.SequenceMatcher(None, target, " ".join(c.split()).upper().strip('"')).ratio()
                    for c in cands)
            if r > best_r:
                best, best_r, best_fill = o, r, o.get("container") or "?"
        if best is None or best_r < 0.45:
            out.append("%s=not found" % kind)
        else:
            out.append("%s=%s%s" % (kind, best_fill, "" if best_fill == expect else
                                    " (want %s)" % expect))
    return "; ".join(out)


def print_inches(row, w_px, h_px):
    """How many printed INCHES this panel's full width and height occupy.

    shape.py measures letters in pixels and converts at a house 220 PPI, which is right only when the
    render is exactly print resolution. This book's panels are laid out at 268-425 PPI, so pixels
    divided by 220 flattered every cap height by 1.2x-1.9x. Legibility is about the printed page, so
    the panel's own inches win, and the assumed PPI is reported when a row has none.

    Callers hold positions as a percentage of the image, so this returns TOTAL inches, not inches per
    pixel: a span's millimetres are its fraction of the image times these.
    """
    nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", row.get("print_in") or "")]
    if len(nums) >= 2 and min(nums) > 0:
        return nums[0], nums[1]
    return w_px / PRINT_PPI, h_px / PRINT_PPI


def score_row(row, do_read=True):
    png = Path(row.get("output") or "")
    if not png.is_absolute():
        png = ROOT / png
    if not png.is_file():
        return {"notes": "no output file at " + str(png)}
    import shape as S
    from PIL import Image
    w_px, h_px = Image.open(png).size
    inch_px, inch_py = print_inches(row, w_px, h_px)
    objs = S.objects(str(png))
    form, dets = [], []
    for gi, o in enumerate(objs):
        form.append("%s = %s[%s] @%s" % (" / ".join(o["texts"])[:30], o["kind"],
                                         o.get("container") or "?",
                                         ",".join(str(int(v)) for v in o["pct"])))
        for d in o["dets"]:
            dets.append({"text": d["text"], "conf": d["conf"], "pct": d["pct"], "obj": gi,
                         "h_mm": round((d["pct"][3] - d["pct"][1]) / 100.0 * inch_py * 25.4, 2)})
    authored = row.get("authored_text") or ""
    heights = [d["h_mm"] for d in dets if d["h_mm"] > 1.0]
    edge = [d for d in dets if any(v <= 1.0 or v >= 99.0 for v in d["pct"][:2] + d["pct"][2:])]
    extra = len([d for d in dets if difflib.SequenceMatcher(None, d["text"].lower(), authored.lower()).ratio() < 0.45
                 and not any(w in d["text"].lower() for w in authored.lower().split())])
    faces = face_rects(row)
    hits = over_faces(dets, faces)
    vals = {
        "rendered_text": " | ".join(d["text"] for d in dets),
        "accuracy": judge(authored, dets) if authored else ("no text asked for, %d object(s) found" % len(objs)),
        "cap_height_mm": ";".join(str(h) for h in sorted(heights)),
        "crosses_border": "yes" if edge else "no",
        "face_overlap": ("yes: " + "; ".join(hits)) if hits else ("no" if faces else ""),
        "form_colour": form_colour(row, objs),
        "lettering_form": " ; ".join(form),
        "ocr_boxes": json.dumps(dets),
        "extra_text": extra,
        "notes": "scored",
    }
    if do_read:
        from vision_inspect import ask
        vals["editor_read"] = ask([str(png)], READ_QUESTION + "\nRequested beat and lettering for this panel:\n" + authored,
                                  long_side=1536, max_tokens=900).strip()
    return vals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm"), ap.add_argument("--page", type=int), ap.add_argument("--panel", type=int), ap.add_argument("--seed", type=int)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="just list what still needs scoring")
    ap.add_argument("--no-read", action="store_true", help="skip the vision read, re-measure only")
    a = ap.parse_args()

    with CSV.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
        fields = list(rows[0].keys()) if rows else []
    if "ocr_boxes" not in fields:
        fields.append("ocr_boxes")
    for extra in ("editor_read", "lettering_form", "extra_text", "face_overlap", "form_colour"):
        if extra not in fields:
            fields.append(extra)

    if a.all:
        todo = [r for r in rows if not r.get("accuracy")]
    else:
        todo = [r for r in rows if r.get("arm") == a.arm and (a.page is None or r.get("page") == str(a.page))
                and (a.panel is None or r.get("panel") == str(a.panel)) and (a.seed is None or r.get("seed") == str(a.seed))]
    if not todo:
        raise SystemExit("no rows matched")
    print("%d row(s) to score" % len(todo))
    if a.dry_run:
        for r in todo:
            print("  %s p%s panel %s s%s -> %s" % (r.get("arm"), r.get("page"), r.get("panel"), r.get("seed"), r.get("output")))
        return

    for r in todo:
        vals = score_row(r, do_read=not a.no_read)
        # A vision read comes back with whatever line endings its server used. Inside a quoted CSV
        # field that is invisible to readers and fatal to fossil, which refuses to commit a file
        # with mixed endings - so line endings are settled here, at the write, not by hand later.
        r.update({k: (v.replace("\r\n", "\n").replace("\r", "\n") if isinstance(v, str) else v)
                  for k, v in vals.items()})
        print("%s p%s panel %s s%s\n  OCR: %s\n  verdict: %s\n  cap heights mm: %s | crosses border: %s\n  read: %s\n"
              % (r.get("arm"), r.get("page"), r.get("panel"), r.get("seed"), vals.get("rendered_text"),
                 vals.get("accuracy"), vals.get("cap_height_mm"), vals.get("crosses_border"),
                 (vals.get("editor_read") or "")[:600]))
        tmp = CSV.with_suffix(".tmp")
        with tmp.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        tmp.replace(CSV)
    print("csv: %s" % CSV)


if __name__ == "__main__":
    main()
