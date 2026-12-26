"""Quality + regression test for the derived-layout renderer."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import fitz

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
BOX = ROOT / "_quality"
if BOX.exists():  # a stale sandbox is how an old artefact gets mistaken for a fresh one
    shutil.rmtree(BOX)
MF = str(BOX / "comic_manifest.json")

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (" -- " + str(detail) if detail else ""))
    if not cond:
        fails.append(name)


BOX.mkdir(exist_ok=True)
(BOX / "pages").mkdir(exist_ok=True)
os.chdir(BOX)
# The lesson store is read at import time by every tool that prints one, so a suite that let it point at
# the real `learnings.db` would both pollute the pipeline's memory and make these checks depend on it.
os.environ["COMIC_LEARNINGS_DB"] = str(BOX / "learnings.db")

import cv2
import numpy as np
from tools import comic_shapes as shapes
from tools.comic_shapes import region_ink
from tools.render_comic_page import art_ink, render_comic_page
from tools.render_comic_panel import render_comic_panel as _render_panel

_assemble_page = render_comic_page


def render_comic_page(page_num, manifest_path=MF, **kw):
    """Fixture shorthand for the real flow: finish every panel on the page, THEN assemble it.

    A page render no longer letters anything, so a test that wants a lettered sheet has to work the
    panels first - one at a time, in order, exactly as the pipeline does. Every panel's notes are kept
    in the returned text, because that is what these checks assert on.
    """
    with open(manifest_path, encoding="utf-8") as fh:
        panels = json.load(fh)["pages"][str(page_num)]["panels"]
    log = [_render_panel(page_num, int(pid), manifest_path=manifest_path)
           for pid in sorted(panels, key=int)]
    return "\n".join(log) + "\n" + _assemble_page(page_num, manifest_path=manifest_path, **kw)

for name, col in (("gray_a.png", (237, 245, 255)), ("gray_b.png", (255, 242, 235))):
    cv2.imwrite(name, np.full((341, 429, 3), col, np.uint8))

# ---- page built the new way: no coordinates except the tail anchors ------
json.dump({"title": "q", "pages": {"1": {
    "page_goal": "g", "grid_matrix": [[1, 1], [2, 2]], "page_elements": [],
    "panels": {
        "1": {"beat_type": "establishing", "story_beat": "x", "dialogue_load": "heavy",
              "pdf_rect": [24.0, 24.0, 453.0, 365.0], "border": True, "final_image": "gray_a.png",
              "lines": [], "elements": [
                  {"style": "caption", "text": "MEANWHILE, ABOVE THE ROOFTOPS OF BOCA RATON...",
                   "corner": "top-left", "font_size": 10},
                  {"style": "speech", "text": "Watch out! It's coming right over the ledge!",
                   "tail_tip_pct": [32, 62], "direction": "above", "font_size": 10.5},
                  {"style": "thought", "text": "Even with two speakers close together, my thought cloud shifts clear!",
                   "tail_tip_pct": [44, 66], "font_size": 10.5},
                  {"style": "sfx", "text": "WHOOSH!", "start_pct": [12, 86], "path_end_pct": [86, 78],
                   "font_size": 30, "text_color": [0.25, 0.85, 1.0]},
              ]},
        "2": {"beat_type": "climax_splash", "story_beat": "x", "dialogue_load": "heavy",
              "pdf_rect": [24.0, 381.0, 453.0, 714.0], "border": True, "final_image": "gray_b.png",
              "lines": [], "elements": [
                  {"style": "shout", "text": "KRAK-THOOM!", "tail_tip_pct": [64, 58], "direction": "above",
                   "font_size": 20, "fill": [1.0, 0.9, 0.15], "text_color": [0.85, 0.1, 0.1]},
                  {"style": "speech", "text": "Every single shape, bubble, and SFX curve is pure vector PDF!",
                   "tail_tip_pct": [64, 30], "direction": "below", "font_size": 10.5},
              ]},
    }}}}, open(MF, "w", encoding="utf-8"), indent=2)

out = render_comic_page(1, manifest_path=MF)
check("derived page renders with nothing dropped", "does not fit" not in out, out[-220:])

with fitz.open("pages/page_01.pdf") as d:
    words = " ".join(d[0].get_text().split()).upper()
tight = words.replace("-", "").replace(" ", "")  # a compound word may break after its hyphen
for w in ("MEANWHILE", "BOCA RATON", "WATCH OUT", "LEDGE", "SHIFTS CLEAR", "PURE VECTOR", "KRAK-THOOM"):
    check(f"every word is drawn ({w})", w.replace("-", "").replace(" ", "") in tight, "")
ORIG = json.load(open(MF, encoding="utf-8"))

m = json.load(open(MF, encoding="utf-8"))
els = [e for p in m["pages"]["1"]["panels"].values() for e in p["elements"]]
check("derived placement recorded for inspection", all("placed_pct" in e for e in els), [e.get("placed_pct") for e in els])

def pibox(page_no, idx, el):
    pr = m["pages"]["1"]["panels"][page_no]["pdf_rect"]
    x0, y0, x1, y1 = el["placed_pct"]
    return fitz.Rect(pr[0] + x0 / 100 * (pr[2] - pr[0]), pr[1] + y0 / 100 * (pr[3] - pr[1]),
                     pr[0] + x1 / 100 * (pr[2] - pr[0]), pr[1] + y1 / 100 * (pr[3] - pr[1]))

p1 = [e["placed_pct"] for e in m["pages"]["1"]["panels"]["1"]["elements"]]
p2 = [e["placed_pct"] for e in m["pages"]["1"]["panels"]["2"]["elements"]]
from tools.render_comic_page import INSET

# A panel is composed on its own page and clipped by its frame, so a shape may hang over the edge -
# what must never leave the panel is the type inside it.
words_in = []
for pno, pg in m["pages"]["1"]["panels"].items():
    for e in pg["elements"]:
        if e["style"] not in INSET or e["style"] == "sfx" or not e.get("placed_pct"):
            continue
        x0, y0, x1, y1 = e["placed_pct"]
        ix, iy = INSET[e["style"]]
        w, h = x1 - x0, y1 - y0
        words_in.append((pno, e["style"], [x0 + w * ix, y0 + h * iy, x1 - w * ix, y1 - h * iy]))
check("a shape may hang over the frame, but its words never do",
      all(-0.6 <= r[0] and -0.6 <= r[1] and r[2] <= 100.6 and r[3] <= 100.6 for _, _, r in words_in),
      [r for _, _, r in words_in if not (-0.6 <= r[0] and r[2] <= 100.6 and -0.6 <= r[1] and r[3] <= 100.6)],
      )
check("no shape was thrown off its panel",
      all(r[2] > 0 and r[3] > 0 and r[0] < 100 and r[1] < 100 for _, _, r in words_in), words_in[:3])
bubbled = [(i, e) for i, e in enumerate(m["pages"]["1"]["panels"]["1"]["elements"])
           if e["style"] in ("speech", "thought", "whisper", "shout")]
box_of = {i: pibox("1", i, e) for i, e in bubbled}
b = [box_of[i] for i, _ in bubbled]
pairs = [(bubbled[i][0], bubbled[j][0]) for i in range(len(b)) for j in range(i + 1, len(b))
         if b[i].intersects(b[j])]
check("bubbles on near-identical anchors are separated or reported", not pairs or "overlaps" in out, pairs)

import tools.comic_shapes as shapes

el1 = m["pages"]["1"]["panels"]["1"]["elements"][1]
tip = (24 + el1["tail_tip_pct"][0] / 100 * 429, 24 + el1["tail_tip_pct"][1] / 100 * 341)
check("tail tip is outside its own bubble", shapes.tail_outside_bubble(box_of[1], tip), (tip, box_of[1]))

from tools.render_comic_page import INSET

FONT = shapes.get_font(r"C:\Windows\Fonts\comic.ttf")
for e in m["pages"]["1"]["panels"]["1"]["elements"]:
    if e["style"] in ("speech", "thought", "shout"):
        box = pibox("1", 0, e)
        ix, iy = INSET[e["style"]]
        inner_w, inner_h = box.width * (1 - 2 * ix), box.height * (1 - 2 * iy)
        size = e.get("used_font_size", e["font_size"])
        n = len(shapes.wrap_text_px(e["text"].upper(), inner_w - shapes.BOX_SLACK[1], FONT,
                                    size).splitlines())
        need = shapes.text_block_height(size, n)
        check(f"{e['style']} has room for its {n} lines at {size}pt", need <= inner_h + 0.5,
              (round(inner_h, 1), round(need, 1)))

# ---- the footprint rule: type flexes before a bubble is allowed to grow --
# The budget is an area: a shape may trade width for height so it can hug its words, but it may not
# take more of the panel than the cap, and it may not run past the panel's own edges.
BUDGET = 10000 * shapes.BUBBLE_FRAC[0] * shapes.BUBBLE_FRAC[1]
for pid, panel in m["pages"]["1"]["panels"].items():
    for e in panel["elements"]:
        if e["style"] in ("speech", "thought", "whisper", "shout") and "placed_pct" in e:
            w_pct, h_pct = e["placed_pct"][2] - e["placed_pct"][0], e["placed_pct"][3] - e["placed_pct"][1]
            check(f"panel {pid} {e['style']} stays inside the panel budget",
                  w_pct * h_pct <= BUDGET * 1.2 and w_pct < 104 and h_pct < 104,
                  (round(w_pct, 1), round(h_pct, 1), round(w_pct * h_pct / BUDGET, 2),
                   e.get("used_font_size")))

# a bubble that would be huge at its authored size must come back smaller, with smaller type
data = json.load(open(MF, encoding="utf-8"))
big = data["pages"]["1"]["panels"]["1"]["elements"][1]
big["font_size"], big["tail_tip_pct"] = 20.0, [50, 86]
big["text"] = "EVERY BUBBLE IN THIS PANEL HAS TO SHARE THE ROOM WITH FOUR OTHER SPEAKERS TODAY"
big.pop("max_chars", None)
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out = render_comic_page(1, manifest_path=MF)
e1 = json.load(open(MF, encoding="utf-8"))["pages"]["1"]["panels"]["1"]["elements"][1]
check("over-sized type is reduced instead of inflating the bubble",
      float(e1.get("used_font_size") or 99) <= shapes.TYPE_CEILING, e1.get("used_font_size"))
check("the ceiling is recorded in the data, not just applied",
      e1.get("used_font_size") == shapes.TYPE_CEILING
      and float(e1.get("font_size", 0)) > shapes.TYPE_CEILING,
      (e1.get("font_size"), e1.get("used_font_size")))
check("and the bubble still respects the panel budget",
      (e1["placed_pct"][2] - e1["placed_pct"][0]) * (e1["placed_pct"][3] - e1["placed_pct"][1])
      <= BUDGET * 1.2 and all(-2 <= v <= 102 for v in e1["placed_pct"]),
      (e1["placed_pct"], e1.get("used_font_size")))
check("every word survives the smaller type",
      all(w in " ".join(fitz.open("pages/page_01.pdf")[0].get_text().split()).upper()
          for w in ("BUBBLE", "SPEAKERS", "TODAY")), out[-110:])

# ---- autofit guarantees text at hostile sizes ----------------------------
json.loads  # noqa
for size in (18, 26, 40):
    data = json.load(open(MF, encoding="utf-8"))
    data["pages"]["1"]["panels"]["1"]["elements"][1]["font_size"] = size
    data["pages"]["1"]["panels"]["1"]["elements"][1]["text"] = \
        ORIG["pages"]["1"]["panels"]["1"]["elements"][1]["text"]
    data["pages"]["1"]["panels"]["1"]["elements"][1]["tail_tip_pct"] = [50, 80]
    json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
    out = render_comic_page(1, manifest_path=MF)
    with fitz.open("pages/page_01.pdf") as d:
        ok = "LEDGE" in " ".join(d[0].get_text().split()).upper()
    shrunk = "shrank" in out or "type set" in out
    check(f"hostile {size}pt type still renders its words (shrunk={shrunk})", ok, out[-110:])

# ---- artwork keeps its proportions: the frame is a window, never a stretcher -------------
from PIL import Image

pr = m["pages"]["1"]["panels"]["2"]["pdf_rect"]
pw_pts, ph_pts = pr[2] - pr[0], pr[3] - pr[1]


def panel_2(art, **fields):
    """Point panel 2 at a drawing, work that panel the way the pipeline does, report what it wrote."""
    data = json.load(open(MF, encoding="utf-8"))
    p = data["pages"]["1"]["panels"]["2"]
    p["elements"], p["final_image"] = [], art
    for k in ("fit", "fit_image", "scaled_pct", "trimmed_pct", "work_px", "frame_win_pct",
              "panel_pdf", "panel_stamp", "lettering_tries", "headroom_pct"):
        p.pop(k, None)
    p.update(fields)
    json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
    out = _render_panel(1, 2, manifest_path=MF)
    return json.load(open(MF, encoding="utf-8"))["pages"]["1"]["panels"]["2"], out


wide = BOX / "pages" / "wide_art.jpg"
Image.new("RGB", (1024, 512), (190, 40, 40)).save(wide)
after, out = panel_2("pages/wide_art.jpg")
check("artwork of the wrong shape is not re-encoded to fit", "fit_image" not in after,
      (after.get("fit_image"), out[-140:]))
check("it is kept at the size it was drawn", after.get("work_px") == [1024, 512], after.get("work_px"))
with fitz.open(after["panel_pdf"]) as d:
    box = d[0].cropbox
    scales = [round(fitz.Rect(i["bbox"]).width / i["width"], 3) for i in d[0].get_image_info()]
    check("the window cut out of it is exactly the panel's shape",
          abs(box.width / box.height - pw_pts / ph_pts) < 0.002,
          (round(box.width), round(box.height), (pw_pts, ph_pts)))
    check("and the drawing keeps one even scale, so nothing in it is stretched",
          len(set(scales)) < 2, scales)
check("what the window gave up is recorded as bleed", after.get("bleed_pct", 0) > 4.0,
      after.get("bleed_pct"))
check("and the note asks for the panel's own px target", "draw at" in out, out[-160:])

exact = BOX / "pages" / "exact_art.jpg"
Image.new("RGB", (int(pw_pts) * 2, int(ph_pts) * 2), (40, 120, 190)).save(exact)
after, out = panel_2("pages/exact_art.jpg")
check("artwork already the frame's shape is used untouched",
      "fit_image" not in after and "outside the window" not in out, (after.get("fit_image"), out[-120:]))
with fitz.open(after["panel_pdf"]) as d:
    pm = d[0].get_pixmap(matrix=fitz.Matrix(0.3, 0.3))
    skin = np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width, pm.n)[..., :3]
corners = np.stack([skin[0, 0], skin[0, -1], skin[-1, 0], skin[-1, -1]])
check("and it fills the frame instead of leaving paper at the edges",
      all(np.abs(c - (40, 120, 190)).max() < 24 for c in corners), corners.tolist())

near = BOX / "pages" / "near_art.jpg"
Image.new("RGB", (800, 611), (60, 160, 60)).save(near)  # 1.6% off the panel's ratio
after, out = panel_2("pages/near_art.jpg")
check("a near miss is cut out of the bleed with no re-encoding",
      "fit_image" not in after and "outside the window" not in out,
      (after.get("fit_image"), out[-120:]))

for mode, expect in (("contain", "letterboxed"), ("stretch", "circles come out as eggs")):
    after, out = panel_2("pages/wide_art.jpg", fit=mode)
    check(f'fit: "{mode}" is honoured', expect in out, out[-160:])

# ---- manifest IO: atomic writes and self-repair --------------------------
torn = BOX / "torn.json"
with open(torn, "w", encoding="utf-8") as fh:
    json.dump(json.load(open(MF, encoding="utf-8")), fh, indent=2)
with open(torn, "a", encoding="utf-8") as fh:
    fh.write('\n          "final_image": "x.jpg"\n        }\n      }\n    }\n  }\n}\n')
from tools.manifest_edit import _load as ml

repaired = ml(str(torn))
check("a torn manifest is repaired instead of failing", "pages" in repaired, list(repaired)[:4])
check("the repaired file is valid JSON on disk",
      "pages" in json.load(open(torn, encoding="utf-8")), "")

# ---- regression: the old coordinate style must still render --------------
live = ROOT / "comic_manifest.json"
if live.exists() and any(e for p in json.load(open(live, encoding="utf-8")).get("pages", {}).values()
                         for e in p.get("panels", {}).values() if e.get("elements")):
    shutil.copy(live, MF)
    for f in (ROOT / "pages").glob("page_01_panel_*_final.jpg"):
        shutil.copy(f, BOX / "pages" / f.name)
    out = render_comic_page(1, manifest_path=MF)
    with fitz.open("pages/page_01.pdf") as d:
        text = " ".join(d[0].get_text().split()).upper()
    check("legacy rect_pct page still renders", "Rendered" in out, out[:80])
    page_text = " ".join(fitz.open("pages/page_01.pdf")[0].get_text().split()).upper()
    tight = page_text.replace("-", "").replace(" ", "")
    pathy, flat = [], []
    for p in json.load(open(MF, encoding="utf-8"))["pages"]["1"]["panels"].values():
        for e in p["elements"]:
            (pathy if (e.get("path_pct") or e.get("path_end_pct")) else flat).append(
                str(e.get("text", "")).upper())
    authored = [w for t in flat for w in t.split() if len(w) > 4]
    missing = [w for w in authored if w.replace("-", "").replace(" ", "") not in tight]
    check("every letter of the curved SFX lettering is on the page",
          all(set(w) <= set(page_text.replace(" ", "")) for w in pathy), pathy)
    check("every word of the real page's lettering survives", not missing, (len(authored), missing[:6]))
    check("legacy page reports nothing unfixable", "does not fit" not in out, out[-200:])
    check("derived placement recorded on legacy page too",
          all("placed_pct" in e for p in json.load(open(MF, encoding="utf-8"))["pages"]["1"]["panels"].values()
              for e in p["elements"]), "")

    a = fitz.open("pages/page_01.pdf")[0].get_pixmap(dpi=110)
    ia = cv2.imdecode(np.frombuffer(a.tobytes("png"), np.uint8), cv2.IMREAD_COLOR)
    cv2.imwrite("after.png", ia)

# ---- bubbles hug their words: the box follows the text, never the budget ------------------
for txt, max_w, why in (("Run!", 20.0, "a two-word bark"),
                        ("Alora, step away from the ward.", 40.0, "one line of dialogue"),
                        ("I only learned the dark arts to stop you, sister. That is the whole of it.",
                         55.0, "a long speech")):
    rep = {}
    r, _w = shapes.compute_bubble_rect(txt, (200, 300), fitz.Rect(0, 0, 429, 333), FONT, 10.5,
                                       "above", report=rep)
    check(f"{why} gets a small bubble at full type",
          r.width <= max_w / 100 * 429 and rep["font_size"] == 10.5 and not rep["oversize"],
          (round(r.width / 429 * 100, 1), rep["font_size"]))

# ---- where the frame sits in a drawing that is bigger than it ----------------------------
art = BOX / "pages" / "tall_art.jpg"
canvas = np.full((900, 600, 3), 90, np.uint8)
canvas[0:24, 288:312] = (0, 0, 255)   # a face, at the very top of the drawing
canvas[-24:, 288:312] = (255, 0, 0)   # expendable floor, at the very bottom
Image.fromarray(canvas).save(art)


def frame_pixels(anchor=None):
    """What the frame shows of the drawing, as pixels, plus the notes that render wrote."""
    data = json.load(open(MF, encoding="utf-8"))
    q = data["pages"]["9"]["panels"]["1"]
    if anchor:
        q["fit_anchor"] = anchor
    else:
        q.pop("fit_anchor", None)
    for k in ("panel_pdf", "panel_stamp", "work_px", "frame_win_pct", "lettering_tries"):
        q.pop(k, None)
    json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
    out = _render_panel(9, 1, manifest_path=MF)
    q = json.load(open(MF, encoding="utf-8"))["pages"]["9"]["panels"]["1"]
    with fitz.open(q["panel_pdf"]) as d:
        pm = d[0].get_pixmap(matrix=fitz.Matrix(0.3, 0.3))
        px = np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width, pm.n)[..., :3]
    return px, out
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["9"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "establishing", "story_beat": "x", "dialogue_load": "none",
    "pdf_rect": [24.0, 24.0, 453.0, 357.0], "border": True, "final_image": "pages/tall_art.jpg",
    "recommended_px": [1152, 896], "frame_px": [960, 746], "cast": [], "face_boxes": [],
    "lines": [], "elements": [{"style": "caption", "text": "BENEATH THE CASTLE",
                               "corner": "bottom-right", "font_size": 9}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
px, out = frame_pixels()
blue = ((px[..., 2] > 150) & (px[..., 0] < 90)).sum()
red = ((px[..., 0] > 150) & (px[..., 2] < 90)).sum()
check("a drawing too tall for its frame is centred on it, keeping the composed middle",
      blue == 0 and red == 0, (px.shape, int(blue), int(red)))
check("the cut is reported as bleed and names the draw target it wants instead",
      "draw at [1152, 896]" in out, out[-200:])
px, _ = frame_pixels("top")
blue = ((px[..., 2] > 150) & (px[..., 0] < 90)).sum()
red = ((px[..., 0] > 150) & (px[..., 2] < 90)).sum()
check('fit_anchor: "top" keeps the top of the drawing and gives up the floor',
      blue > 0 and red == 0, (px.shape, int(blue), int(red)))

# ---- a face is the one thing lettering never hides ---------------------------------------
def hits(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def hide(a, b):
    """Fraction of box `b` that box `a` sits on, both in 0-100% panel space - the same measure the
    renderer uses, so a graze on the edge of a face is not a failure and a hidden face is."""
    ox = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    oy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ox * oy / max((b[2] - b[0]) * (b[3] - b[1]), 1e-9)


data = json.load(open(MF, encoding="utf-8"))
p9 = data["pages"]["9"]["panels"]["1"]
p9["face_boxes"] = [[30, 8, 62, 42]]
p9["elements"] = [{"style": "speech", "text": "I can feel the ward pulling at me, sister.",
                   "tail_tip_pct": [46, 72], "font_size": 10.5}]
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out = render_comic_page(9, manifest_path=MF)
el9 = json.load(open(MF, encoding="utf-8"))["pages"]["9"]["panels"]["1"]["elements"][0]
check("lettering leaves a recorded face readable",
      hide(el9["placed_pct"], p9["face_boxes"][0]) <= shapes.FACE_COVER_MAX,
      (round(hide(el9["placed_pct"], p9["face_boxes"][0]), 2), shapes.FACE_COVER_MAX))
check("and grazing the edge of a face is not reported as a problem",
      "of the face" not in out, out[-160:])


# ---- cast: who is on screen travels with the panel -------------------------
from tools.manifest_edit import edit_manifest
from tools.plan_comic_page import plan_comic_page

msg = plan_comic_page(3, [[1, 1], [2, 2]],
                      {"1": "establishing | the corridor outside the cell | none",
                       "2": "dialogue_closeup | Alora alone, glaring | light"},
                      page_goal="Two sisters argue.", manifest_path=MF)
man = json.load(open(MF, encoding="utf-8"))
p3 = man.get("pages", {}).get("3", {}).get("panels", {})
check("planning seeds a cast and a face_boxes list on every panel",
      bool(p3) and all("cast" in p and "face_boxes" in p for p in p3.values()), p3.get("1"))
def _area(v):
    return v[0] * v[1]


def _ratio(v):
    return v[0] / v[1]


check("planning draws for bleed: more pixels than the frame, same framing",
      all(_area(v["recommended_px"]) >= 1.3 * _area(v["frame_px"])
          and abs(_ratio(v["recommended_px"]) / _ratio(v["frame_px"]) - 1) <= 0.08
          for v in p3.values()),
      {k: (v["frame_px"], v["recommended_px"]) for k, v in p3.items()})
check("the report shows who each panel has on screen, so a stranger is caught before the draw",
      msg.count('"cast"') == len(p3) and all(v["cast"] == [] for v in p3.values()),
      {k: v["cast"] for k, v in p3.items()})

edit_manifest("pages.3.panels.2.cast", "CHAR_01", manifest_path=MF)
edit_manifest("pages.3.panels.2.face_boxes", "30, 8, 62, 42", manifest_path=MF)
edit_manifest("pages.3.panels.2.lines.-", '{"speaker":"CHAR_02","kind":"speech","text":"You came alone."}',
              manifest_path=MF)
plan_comic_page(3, [[1, 1], [2, 2]],
                {"1": "establishing | the corridor outside the cell | none",
                 "2": "dialogue_closeup | Alora alone, glaring | light"},
                page_goal="Two sisters argue.", manifest_path=MF)
again = json.load(open(MF, encoding="utf-8")).get("pages", {}).get("3", {}).get("panels", {}).get("2", {})
cast = again.get("cast")
check("re-planning keeps the authored cast and adds whoever speaks", cast == ["CHAR_01", "CHAR_02"], cast)
check("re-planning keeps the faces the illustrator recorded",
      again.get("face_boxes") == [30, 8, 62, 42], again.get("face_boxes"))

# ---- the narrator keeps its corner, and open drawing problems stay visible -----------------
data = json.load(open(MF, encoding="utf-8"))
p9 = data["pages"]["9"]["panels"]["1"]
p9["face_boxes"] = [[30, 16, 62, 52]]
p9["elements"] = [{"style": "caption", "text": "ATOMIC STATE COLLEGE", "corner": "top-left",
                   "font_size": 9}]
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
render_comic_page(9, manifest_path=MF)
cap9 = json.load(open(MF, encoding="utf-8"))["pages"]["9"]["panels"]["1"]["elements"][0]
check("a caption dodges a face without abandoning its corner",
      cap9["placed_pct"][1] < 12.0 and not hits(cap9["placed_pct"], p9["face_boxes"][0]),
      cap9["placed_pct"])

from tools.merge_comic_pdf import merge_comic_pdf

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["9"]["panels"]["1"]["qc_flags"] = ["extra arm on the right figure"]
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out = render_comic_page(9, manifest_path=MF)
check("an open anatomy flag is repeated on every render of that page",
      "flagged" in out and "extra arm" in out, out[-250:])
merged = merge_comic_pdf([9], output_pdf="_q_issue.pdf", manifest_path=MF)
check("and it is still open when the issue is compiled",
      "QC STILL OPEN" in merged and "extra arm" in merged, merged)
if os.path.exists("_q_issue.pdf"):
    os.remove("_q_issue.pdf")

# ---- the frame is the last piece of real estate, used only when the panel is full --------------
bounds = fitz.Rect(0, 0, 300, 200)
walls = [fitz.Rect(0, 0, 170, 200), fitz.Rect(170, 0, 300, 62), fitz.Rect(170, 138, 300, 200)]
rep = {}
crowded = shapes.resolve_collisions(fitz.Rect(20, 20, 150, 70), None, walls, bounds, margin=6.0,
                                    pad=8.0, report=rep, inner=(0.12, 0.12))
check("a full panel lets one shape bleed past the frame instead of onto a neighbour",
      rep.get("overhang") and crowded.x1 > bounds.x1 and not any(crowded.intersects(w) for w in walls),
      (tuple(round(v) for v in crowded), rep))
check("and its words are still inside the frame",
      crowded.x1 - crowded.width * 0.12 <= bounds.x1 + 0.01, tuple(round(v, 1) for v in crowded))
rep2 = {}
roomy = shapes.resolve_collisions(fitz.Rect(10, 10, 140, 60), None, [], bounds, margin=6.0,
                                 report=rep2, inner=(0.12, 0.12))
check("a panel with room never wastes space on an overhang",
      not rep2.get("moved") and bounds.contains(roomy), (tuple(round(v) for v in roomy), rep2))

# ---- the panel page is the clip: what hangs over the frame is trimmed, what matters is not -----
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["8"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "establishing", "story_beat": "x", "dialogue_load": "none",
    "pdf_rect": [24.0, 24.0, 300.0, 240.0], "border": True, "final_image": "gray_a.png",
    "cast": [], "face_boxes": [], "qc_flags": [], "lines": [],
    "elements": [{"style": "caption", "text": "THE PART OF THE PANEL THAT FALLS OUTSIDE THE BOOK",
                  "rect_pct": [20, 78, 140, 94], "font_size": 8}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
render_comic_page(8, manifest_path=MF)
hang = json.load(open(MF, encoding="utf-8"))["pages"]["8"]["panels"]["1"]["elements"][0]["placed_pct"]
check("an authored box is allowed to hang over the frame", hang[2] > 100.0, hang)
band = np.asarray(Image.open("pages/page_08_preview.png").convert("RGB"))[
    int(60 * 150 / 72):int(180 * 150 / 72), int(305 * 150 / 72):int(322 * 150 / 72)]
check("and the panel clips what hangs over - the gutter stays paper", bool((band > 250).all()),
      band.reshape(-1, 3).min(axis=0).tolist())

# ---- a face outranks a neighbour: crowded panels share bubbles, never cover heads -------------
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["7"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "dialogue_closeup", "story_beat": "x", "dialogue_load": "heavy",
    "pdf_rect": [24.0, 24.0, 232.0, 292.0], "border": True, "final_image": "gray_a.png",
    "cast": [], "face_boxes": [[36, 8, 62, 34], [12, 56, 38, 82]], "qc_flags": [], "lines": [],
    "elements": [
        {"style": "speech", "text": "The ward holds the whole stair, both ways at once.",
         "tail_tip_pct": [50, 36], "font_size": 10.5},
        {"style": "speech", "text": "Then we take the ladder and it takes the fall.",
         "tail_tip_pct": [26, 52], "font_size": 10.5},
        {"style": "speech", "text": "It will not hold twice, sister, and we both know it.",
         "tail_tip_pct": [55, 40], "font_size": 10.5}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out7 = render_comic_page(7, manifest_path=MF)
p7 = json.load(open(MF, encoding="utf-8"))["pages"]["7"]["panels"]["1"]


def overlap(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


on_face = [(e["text"][:18], e["placed_pct"], f, round(hide(e["placed_pct"], f), 2))
           for e in p7["elements"] for f in p7["face_boxes"]
           if hide(e["placed_pct"], f) > shapes.FACE_COVER_MAX]
check("a crowded panel never hides a face unless it says the panel has to change",
      not on_face or bool(p7.get("split") or p7.get("redraw")),
      (on_face, (p7.get("split") or {}).get("reason")))
covered = []
for e in p7["elements"]:
    a = [e["placed_pct"][0] + (e["placed_pct"][2] - e["placed_pct"][0]) * 0.12,
         e["placed_pct"][1] + (e["placed_pct"][3] - e["placed_pct"][1]) * 0.12,
         e["placed_pct"][2] - (e["placed_pct"][2] - e["placed_pct"][0]) * 0.12,
         e["placed_pct"][3] - (e["placed_pct"][3] - e["placed_pct"][1]) * 0.12]
    covered += [(e["text"][:18], o["text"][:18]) for o in p7["elements"] if o is not e
                and overlap(a, o["placed_pct"])]
check("words are never obscured, and if they must be the panel says what has to change",
      not covered or bool(p7.get("redraw") or p7.get("split")),
      (covered, p7.get("redraw", {}).get("reason"), p7.get("split", {}).get("reason")))
check("a panel that cannot be lettered asks for a second take with the zones to clear",
      not covered or (p7.get("redraw") and p7["redraw"]["quiet_zones_pct"]
                      and "second take" in p7["redraw"]["ask"]) or bool(p7.get("split")),
      p7.get("redraw") or p7.get("split"))

rep = {}
walls = [fitz.Rect(0, 0, 300, 55), fitz.Rect(0, 145, 300, 200),
         fitz.Rect(0, 55, 120, 145), fitz.Rect(200, 55, 300, 145)]
face = fitz.Rect(120, 60, 200, 140)
hard = shapes.resolve_collisions(fitz.Rect(110, 60, 200, 130), None, walls,
                                 fitz.Rect(0, 0, 300, 200), margin=6.0, report=rep,
                                 keepout=[face], inner=(0.12, 0.12))
check("a face outranks a neighbour even when the panel is full",
      shapes.face_cover(hard, [face]) <= shapes.FACE_COVER_MAX
      and (rep.get("crowded") or rep.get("words_obscured")),
      (tuple(round(v) for v in hard), round(shapes.face_cover(hard, [face]), 2), rep))
check("and the solver may graze a face rather than be thrown to the far side of the panel",
      shapes.face_excess(fitz.Rect(120, 60, 146, 78), [face]) == 0.0
      and shapes.face_excess(face, [face]) > 0.0,
      (shapes.face_excess(fitz.Rect(120, 60, 146, 78), [face]), shapes.face_excess(face, [face])))

# ---- too many words for one panel: the panel asks for a panel of its own ----------------------
LONG = [("CHAR_01", "shout", "Enough riddles, Quin! Send your runes to sleep and OPEN THIS DOOR!"),
        ("CHAR_01", "speech", "I'll see you tried before the courts of the realm for what you've done!"),
        ("CHAR_02", "speech", "History will call me savior, not jailer. Everyone agrees I am no villain.")]
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["11"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "dialogue", "story_beat": "the argument", "dialogue_load": "heavy",
    "pdf_rect": [24.0, 24.0, 232.0, 292.0], "border": True, "final_image": "gray_a.png",
    "cast": [], "face_boxes": [], "qc_flags": [],
    "lines": [{"speaker": s, "kind": k, "text": t} for s, k, t in LONG],
    "elements": [{"style": k, "text": t, "tail_tip_pct": [50, 74], "font_size": 10.5}
                 for s, k, t in LONG]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out11 = render_comic_page(11, manifest_path=MF)
p11 = json.load(open(MF, encoding="utf-8"))["pages"]["11"]["panels"]["1"]
check("a panel records what its bubbles cover and what its words would need at proper size",
      0 < p11.get("lettering_frac", 0) <= 1 and p11.get("dialogue_need", 0) >= p11["lettering_frac"],
      (p11.get("lettering_frac"), p11.get("dialogue_need")))
check("once speech bubbles take up most of the panel, the panel asks for another panel",
      "over the 50% ceiling" in out11 and bool(p11.get("split")), out11[-260:])
check("a verdict the words themselves cause says plainly that nudging cannot lift it",
      "from the copy, not the lettering" in out11 and "do not re-render until you have" in out11,
      out11[-320:])
check("the split says how many panels the words are actually worth",
      p11["split"]["panels_needed"] >= 2 and "panels" in p11["split"]["ask"], p11["split"]["ask"])
check("the split names which lines stay and which move on, in order",
      p11["split"]["keep"] and p11["split"]["move"]
      and p11["split"]["keep"] + p11["split"]["move"] == [t for _, _, t in LONG], p11.get("split"))
merged = merge_comic_pdf([11], output_pdf="_q_issue.pdf", manifest_path=MF)
check("an unfinished split is still open when the issue is compiled",
      "too many words for one panel" in merged, merged)
if os.path.exists("_q_issue.pdf"):
    os.remove("_q_issue.pdf")

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["13"] = {"page_goal": "g", "grid_matrix": [[1, 2, 3], [4, 5, 6]], "page_elements": [],
                       "panels": {"1": {
                           "beat_type": "dialogue_closeup", "story_beat": "the argument",
                           "dialogue_load": "heavy", "pdf_rect": [24.0, 24.0, 232.0, 292.0],
                           "border": True, "final_image": "gray_a.png", "cast": [], "face_boxes": [],
                           "qc_flags": [], "split": {"reason": "speech bubbles take up 133% of the panel",
                                                     "ask": "give each line its own panel", "keep": [],
                                                     "move": [], "limit": 0.5, "panels_needed": 3,
                                                     "lettering_frac": 1.331},
                           "lines": [{"speaker": s, "kind": k, "text": t} for s, k, t in LONG]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
plan_msg = plan_comic_page(13, [[1, 2], [3, 4], [5, 6]],
                           {str(i): "dialogue_closeup | the argument, both sisters | moderate"
                            for i in range(1, 7)},
                           page_goal="The argument spills over.", manifest_path=MF)
p13 = json.load(open(MF, encoding="utf-8"))["pages"]["13"]["panels"]["1"]
check("planning measures the dialogue a panel is being asked to hold",
      p13.get("dialogue_need", 0) > 0.5, p13.get("dialogue_need"))
check("and says so before anyone draws art that cannot be lettered", "Over-dialogued" in plan_msg,
      plan_msg[-300:])
check("an open split survives re-planning the page", bool(p13.get("split")), p13.get("split"))

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["12"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "reaction", "story_beat": "x", "dialogue_load": "light",
    "pdf_rect": [24.0, 24.0, 232.0, 292.0], "border": True, "final_image": "gray_a.png",
    "cast": [], "face_boxes": [], "qc_flags": [],
    "lines": [{"speaker": "CHAR_01", "kind": "speech", "text": "Hold the lamp."}],
    "elements": [{"style": "speech", "text": "Hold the lamp.", "tail_tip_pct": [46, 66],
                  "font_size": 10.5}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out12 = render_comic_page(12, manifest_path=MF)
p12 = json.load(open(MF, encoding="utf-8"))["pages"]["12"]["panels"]["1"]
check("a panel that can hold its dialogue is never told to split",
      not p12.get("split") and p12["lettering_frac"] <= 0.33,
      (p12.get("lettering_frac"), p12.get("split")))

# ---- bubbles hug their speaker's side of the frame and read downward --------------------------
pnl = fitz.Rect(0, 0, 208.5, 268.8)
L = shapes.compute_bubble_rect("The ward holds the whole stair, both ways at once.", (58, 214),
                               pnl, FONT, 10.5)[0]
R = shapes.compute_bubble_rect("Then we take the ladder and it takes the fall.", (152, 214),
                               pnl, FONT, 10.5)[0]
check("a bubble hugs its speaker's side of the frame instead of settling in the middle",
      (L.x0 + L.x1) / 2 < pnl.width / 2 < (R.x0 + R.x1) / 2,
      (tuple(round(v) for v in L), tuple(round(v) for v in R)))

first, _ = shapes.compute_bubble_rect("First the ward, then the ladder, then the fall itself.",
                                      (58, 240), pnl, FONT, 10.5)
centre = ((first.x0 + first.x1) / 2, (first.y0 + first.y1) / 2)
second, _ = shapes.compute_bubble_rect("And if it breaks before the landing, we both know who falls.",
                                       (62, 176), pnl, FONT, 10.5, placed=[first], order_from=centre)
check("the next bubble on the same side never climbs back above the one before it",
      (second.y0 + second.y1) / 2 >= centre[1] - first.height * 0.4,
      (tuple(round(v) for v in first), tuple(round(v) for v in second)))

free, _ = shapes.compute_bubble_rect("Then we take the ladder and it takes the fall.", (152, 214),
                                     pnl, FONT, 10.5, placed=[first])
across, _ = shapes.compute_bubble_rect("Then we take the ladder and it takes the fall.", (152, 214),
                                       pnl, FONT, 10.5, placed=[first], order_from=centre)
check("a reply across the panel is never pushed down by the reading-order rule",
      across.y1 <= free.y1 + 1, (tuple(round(v) for v in across), tuple(round(v) for v in free)))

# ---- a shape hugs its words, whatever the panel's shape or the authored line length -----------
strip = fitz.Rect(0, 0, 429, 163.5)  # a wide banner panel: little height, plenty of width
cloud, said = shapes.compute_bubble_rect("Ollie is perfect.\nToday, I finally tell him everything.",
                                         (150, 100), strip, FONT, 6.5, max_chars=45, font_name="comic",
                                         inner=shapes.TEXT_INSET["thought"], puff=shapes.THOUGHT_PUFF,
                                         keepout=[])
check("a wide-short panel gets a bubble that hugs its words, not a bar of air",
      cloud.width < 0.45 * strip.width
      and cloud.width * cloud.height <= 0.62 * 0.42 * strip.width * strip.height * 1.2,
      (round(cloud.width), round(cloud.height),
       round(cloud.width * cloud.height / (0.62 * 0.42 * strip.width * strip.height), 2)))
check("an authored line length caps a line without dictating every break",
      said.splitlines()[0].startswith("Ollie is perfect."), said)
_, kept = shapes.compute_bubble_rect("First line here.\nSecond sentence is much longer than the first one.",
                                     (100, 120), fitz.Rect(0, 0, 208.5, 268.8), FONT, 10.5,
                                     font_name="comic", keepout=[])
check("the wrap search never un-sets a break the writer put in the line",
      kept.splitlines()[0] == "First line here.", kept)

# ---- a panel that fails the same way N times is told to change the question ---------------
from tools.render_comic_page import _attempt_record, _escalation

stuck = {"final_image": "pages/wide_art.jpg", "frame_win_pct": [8, 8, 92, 92],
         "fallback_px": [1136, 1136], "dialogue_need": 0.44,
         "elements": [{"style": "caption", "text": "ATOMIC STATE COLLEGE", "rect_pct": [2, 2, 40, 12]}]}
band = {"canvas": fitz.Rect(0, 0, 1152, 896), "crop": fitz.Rect(60, 50, 1092, 846)}
notes = []
for _ in range(4):  # the agent keeps hitting render without changing anything
    past, state = _attempt_record(stuck, "redraw", 0.44)
    notes = _escalation(stuck, band, "redraw", past, state[0])
check("a panel re-rendered with nothing changed is called out as a repeat",
      any("identical" in n for n in notes), notes)
check("and it is handed a ladder of fixes rather than the same advice",
      sum(any(k in n for k in ("slide the frame", "fallback_px", "rect_pct")) for n in notes) >= 3, notes)
stuck["frame_win_pct"] = [8, 30, 92, 114]  # somebody finally slid the frame
past, state = _attempt_record(stuck, "redraw", 0.44)
notes = _escalation(stuck, band, "redraw", past, state[0])
check("a lever that was pulled is named as tried and comes off the ladder",
      any("sliding frame_win_pct" in n for n in notes) and not any("slide the frame" in n for n in notes),
      notes)
stuck["fit"] = "cover"  # anything that changes the fingerprint, then a clean render
past, state = _attempt_record(stuck, "clean", 0.2)
check("a render that works stops the nagging", _escalation(stuck, band, "clean", past, state[0]) == [],
      _escalation(stuck, band, "clean", past, state[0]))

# ---- the panel knows how much air the drawing left it --------------------------------------
data = json.load(open(MF, encoding="utf-8"))
q = data["pages"]["9"]["panels"]["1"]
q["face_boxes"] = [[30, 2, 62, 30]]
q["elements"] = [{"style": "caption", "text": "ATOMIC STATE COLLEGE", "corner": "top-left",
                  "font_size": 9}]
for k in ("panel_pdf", "panel_stamp", "lettering_tries", "headroom_pct", "frame_win_pct",
          "fit_anchor", "fit"):
    q.pop(k, None)
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out = _render_panel(9, 1, manifest_path=MF)
q = json.load(open(MF, encoding="utf-8"))["pages"]["9"]["panels"]["1"]
check("the panel records the clear air above its highest head",
      isinstance(q.get("headroom_pct"), (int, float)), q.get("headroom_pct"))
from tools.plan_comic_page import plan_comic_page

pm = str(BOX / "square_manifest.json")
json.dump({"title": "q", "style_bible": {}, "characters": [], "pages": {}}, open(pm, "w"), indent=2)
said = plan_comic_page(1, [[1, 1, 1], [2, 2, 2]],
                       ["establishing | A wide two-shot of the two of them at the ward. | light",
                        "dialogue_closeup | Her reply, over his shoulder. | heavy"],
                       "One band of a panel that a thin drawing cannot hold.", manifest_path=pm)
pp = json.load(open(pm, encoding="utf-8"))["pages"]["1"]["panels"]
check("every planned panel carries a square fallback its frame can be cut from",
      all(p["fallback_px"] == [p["fallback_px"][0]] * 2 and p["fallback_px"][0] >= max(p["frame_px"])
          for p in pp.values()),
      [(k, p["fallback_px"], p["frame_px"]) for k, p in pp.items()])
check("and the plan tells the illustrator to fall back to it when a take has no lettering room",
      "fallback_px" in said and "frame_win_pct" in said, said[-260:])

from tools.overlay_bubble_grid import overlay_bubble_grid

_grid = overlay_bubble_grid.forward  # the undecorated function: these checks want the return string


def grid_lines(path, vertical=True, span=1000):
    """Positions of the cyan ruler lines, as fractions of the image."""
    img = cv2.imread(path)
    h, w = img.shape[:2]
    counts = ((img[:, :, 0] < 150) & (img[:, :, 1] > 140) & (img[:, :, 2] > 140)).sum(
        axis=0 if vertical else 1)
    idx = [i for i, c in enumerate(counts) if c > 0.45 * (h if vertical else w)]
    groups, cur = [], idx[:1]
    for i in idx[1:]:
        if i - cur[-1] <= 3:
            cur.append(i)
        else:
            groups.append(sum(cur) / len(cur) / span)
            cur = [i]
    if cur:
        groups.append(sum(cur) / len(cur) / span)
    return groups


cv2.imwrite("grid_src.png", np.full((600, 1000, 3), 255, np.uint8))
_gmsg = _grid("grid_src.png", "grid_win.png", 8, "8.55, 8.55, 91.45, 91.45")
_cols = grid_lines("grid_win.png")
# That window puts the ruler's x:50 at the drawing's 50.0% and its x:87.5 at 86.0%.
check("the grid ruler spans the frame window, so its numbers are the manifest's numbers",
      len(_cols) >= 6 and min(abs(c - 0.50) for c in _cols) < 0.01
      and min(abs(c - (8.55 + 0.875 * (91.45 - 8.55)) / 100) for c in _cols) < 0.01,
      [round(c * 100, 1) for c in _cols])
check("the windowed grid note names the window it used and the bleed it dimmed",
      "frame_win_pct" in _gmsg and "bleed" in _gmsg, _gmsg[-70:])
check("the bleed outside the frame is dimmed so it reads as off-panel",
      bool((cv2.imread("grid_win.png")[4, 20] < 160).all()),
      "corner pixel " + str(cv2.imread("grid_win.png")[4, 20].tolist()))
_gmsg = _grid("grid_src.png", "grid_all.png", 8)
check("a grid drawn over a whole drawing says its numbers are not the frame's",
      "WARNING" in _gmsg and "frame_win_pct" in _gmsg and "preview" in _gmsg, _gmsg[-80:])
check("an unwindowed grid still runs edge to edge",
      min(abs(c - 0.5) for c in grid_lines("grid_all.png")) < 0.01,
      [round(c * 100, 1) for c in grid_lines("grid_all.png")])


# ---- an issue folder is not the project folder: the launcher and the media root come apart ------
srv = ROOT / "diffsynth-media-generator" / "server.py"
probe = subprocess.run(
    [sys.executable, "-c",
     "import importlib.util,os\n"
     "spec=importlib.util.spec_from_file_location('s',os.environ['SRV'])\n"
     "m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)\n"
     "print(int(m.IMAGE_SCRIPT.is_relative_to(os.environ['COMIC_PROJECT_DIR'])))\n"
     "print(m.media('pages/p.jpg'))",
     ],
    env={**os.environ, "SRV": str(srv), "COMIC_PROJECT_DIR": str(ROOT),
         "COMIC_MEDIA_DIR": str(BOX / "issue")},
    capture_output=True, text=True)
lines = probe.stdout.split()
check("the media server keeps its worker in the project and its output in the issue",
      lines[:1] == ["1"] and len(lines) > 1 and Path(lines[1]) == (BOX / "issue" / "pages" / "p.jpg").resolve(),
      probe.stdout.strip() or probe.stderr[-200:])
check("and it still finds the worker script whatever the working directory",
      subprocess.run([sys.executable, "-c",
                      f"import importlib.util,os,sys\nspec=importlib.util.spec_from_file_location('s',"
                      f"os.environ['SRV'])\nm=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)"
                      f"\nprint(int(m.IMAGE_SCRIPT.is_file()))",
                      ],
                     env={**os.environ, "SRV": str(srv), "COMIC_PROJECT_DIR": str(ROOT)},
                     capture_output=True, text=True, cwd=str(BOX)).stdout.strip() == "1",
      srv.name)


# ---- the face the book is set in, and what may be bigger than the reading size ------------------
import tools.render_comic_page as _rcp
from tools.render_comic_panel import render_comic_panel as _rp_tool

check("the book is lettered in the heavy face, not the regular one that reads grey",
      shapes.HOUSE_FONT.lower().endswith("comicbd.ttf") and os.path.exists(shapes.HOUSE_FONT)
      and _rcp.HOUSE_FONT == shapes.HOUSE_FONT, shapes.HOUSE_FONT)
def _defaults(f):  # @tool wraps the function; its defaults live in the closure
    fn = getattr(f, "forward", f)
    for cell in (fn.__closure__ or ()):
        if callable(cell.cell_contents):
            return [str(v) for v in (cell.cell_contents.__defaults__ or ())]
    return [str(v) for v in (f.__defaults__ or ())]


check("and both render tools default to it rather than the skinny sibling",
      all(shapes.HOUSE_FONT in _defaults(f) for f in (_assemble_page, _rp_tool)),
      {getattr(f, "name", "?"): [v for v in _defaults(f) if "comic" in v.lower()]
       for f in (_assemble_page, _rp_tool)})
check("bold costs no extra room: identical line height to the regular face at the same size",
      abs(shapes.text_block_height(9.0, 4, shapes.get_font(shapes.HOUSE_FONT))
          - shapes.text_block_height(9.0, 4,
                                     shapes.get_font(r"C:\Windows\Fonts\comic.ttf"))) < 0.01,
      round(shapes.text_block_height(9.0, 4, shapes.get_font(shapes.HOUSE_FONT)), 3))

silent = str(BOX / "silent_manifest.json")
silent_doc = {"title": "q", "pages": {"1": {
    "page_goal": "g", "grid_matrix": [[1]], "page_elements": [],
    "panels": {"1": {"beat_type": "dialogue_closeup", "story_beat": "x", "dialogue_load": "light",
                     "pdf_rect": [24.0, 24.0, 453.0, 240.0], "border": True,
                     "final_image": "gray_a.png", "recommended_px": [429, 221],
                     "frame_px": [429, 221],
                     "lines": [{"kind": "speech", "text": "The door is not a door."}]}}}}}
json.dump(silent_doc, open(silent, "w"), indent=1)
said = _render_panel(1, 1, manifest_path=silent)
check("a panel whose words were never drawn says NOT LETTERED instead of clean",
      "NOT LETTERED" in said and "1 line of dialogue authored" in said, said[-300:])
q = json.load(open(silent, encoding="utf-8"))
# One panel lettered, one left silent: the page as a whole has type on it, so the zero-text gate does
# not fire and only the per-panel check can notice the half-finished one.
q["pages"]["1"]["panels"]["1"]["elements"] = [{"style": "speech", "text": "The door is not a door.",
                                               "tail_tip_pct": [40, 72]}]
q["pages"]["1"]["panels"]["2"] = dict(q["pages"]["1"]["panels"]["1"], pdf_rect=[24.0, 264.0, 453.0, 480.0],
                                      elements=[], lines=[{"kind": "speech", "text": "Then what is it?"}])
json.dump(q, open(silent, "w"), indent=1)
_render_panel(1, 2, manifest_path=silent)  # panel 2 gets a PDF, so "silent" is the only thing wrong
_render_panel(1, 1, manifest_path=silent)
said = render_comic_page(1, manifest_path=silent)
check("and the page refuses to assemble over one silent panel beside a lettered one",
      "INCOMPLETE" in said and "silent" in said and "panel 2" in said.lower(), said[-320:])

q = json.load(open(silent, encoding="utf-8"))
# A run stopped between writing the path and writing the pixels leaves a manifest that claims art the
# disk has never seen. That has to be louder than a blank rectangle on the page.
q["pages"]["1"]["panels"]["2"]["final_image"] = "pages/page_01_panel_02_final.jpg"
json.dump(q, open(silent, "w"), indent=1)
said = render_comic_page(1, manifest_path=silent)
check("art the manifest promises but the disk never got is named, not drawn blank",
      "does not exist" in said and "never written" in said, said[-300:])

q = json.load(open(silent, encoding="utf-8"))
q["pages"]["1"]["panels"]["1"]["elements"] = [{"style": "sfx", "text": "KRUNCH!",
                                               "center_pct": [50, 40], "font_size": 19.0}]
q["pages"]["1"]["panels"]["1"]["lines"] = []
json.dump(q, open(silent, "w"), indent=1)
said = _render_panel(1, 1, manifest_path=silent)
big = json.load(open(silent, encoding="utf-8"))["pages"]["1"]["panels"]["1"]["elements"][0]
check("a sound effect keeps its size, because an outline only reads at size",
      float(big.get("used_font_size") or 19.0) > shapes.TYPE_CEILING and "NOT LETTERED" not in said,
      big.get("used_font_size"))
q["pages"]["1"]["panels"]["1"]["elements"] = [{"style": "speech", "text": "PULL THE LEVER",
                                               "tail_tip_pct": [40, 70], "font_size": 19.0,
                                               "font_path": shapes.HOUSE_FONT}]
json.dump(q, open(silent, "w"), indent=1)
_render_panel(1, 1, manifest_path=silent)
e = json.load(open(silent, encoding="utf-8"))["pages"]["1"]["panels"]["1"]["elements"][0]
check("naming a font on a dialogue bubble does not buy it out of the reading ceiling",
      float(e.get("used_font_size") or 0) <= shapes.TYPE_CEILING, e.get("used_font_size"))

# ---- a note has to be worth reading ---------------------------------------------------------------
# Two kinds of sentence come out of a render, and an agent cannot tell them apart unless the tool says
# which is which: something to fix, and something the solver already dealt with. Anything in the second
# class that no edit could improve should not be printed at all, because an agent will otherwise spend
# the afternoon rendering one panel again to make a sentence go away.
q = json.load(open(silent, encoding="utf-8"))
q["pages"]["1"]["panels"]["1"]["elements"] = [
    {"style": "speech", "text": "The ward is pulling, sister.", "tail_tip_pct": [40, 72],
     "font_size": 17.0}]
q["pages"]["1"]["panels"]["1"]["lines"] = []
q["pages"]["1"]["panels"]["1"]["face_boxes"] = []
json.dump(q, open(silent, "w"), indent=1)
done = _render_panel(1, 1, manifest_path=silent)
check("a panel that passed is told it is finished", "lettered clean" in done, done[-200:])
check("and its notes are labelled as nothing to fix, so nobody re-renders to please one",
      "NOTES" not in done or "no action needed" in done, done[-220:])
src = (ROOT / "tools" / "render_comic_page.py").read_text(encoding="utf-8")
check("nothing is reported that no edit could fix",
      "was moved clear of a neighbour" not in src
      and "the art is mostly a page for words" not in src,
      [s for s in ("was moved clear of a neighbour", "the art is mostly a page for words") if s in src])

# ---- a hand-set box is measured at the width it has -----------------------------------------------
# Three lines of sixteen characters look like they fit a narrow box at the requested size and then draw
# as six, which is how a panel ends up with a bubble a third of its height. The box's own width is what
# the words are measured against, before the type is picked.
q = json.load(open(silent, encoding="utf-8"))
q["pages"]["1"]["panels"]["1"]["elements"] = [
    {"style": "speech", "text": "PATIENCE, LITTLE\nCROWN. YOUR AUNT\nIS COMING DOWN.",
     "rect_pct": [4, 1, 22, 30], "tail_tip_pct": [26, 44], "font_size": 7.0, "max_chars": 16}]
q["pages"]["1"]["panels"]["1"]["lines"] = []
q["pages"]["1"]["panels"]["1"]["face_boxes"] = []
json.dump(q, open(silent, "w"), indent=1)
bal = _render_panel(1, 1, manifest_path=silent)
e = json.load(open(silent, encoding="utf-8"))["pages"]["1"]["panels"]["1"]["elements"][0]
check("an authored box too narrow for its own line breaks re-breaks them instead of growing tall",
      round(e["placed_pct"][3] - e["placed_pct"][1], 1) <= 32.0 and "re-broken to the width" in bal,
      (e["placed_pct"], bal[-200:]))

# ---- hiding a face versus grazing one -------------------------------------------------------------
q = json.load(open(silent, encoding="utf-8"))
q["pages"]["1"]["panels"]["1"]["lines"] = []
q["pages"]["1"]["panels"]["1"]["face_boxes"] = [[30, 28, 60, 50]]
q["pages"]["1"]["panels"]["1"]["elements"] = [
    {"style": "speech", "text": "The ward is pulling, sister, and it will not wait.",
     "rect_pct": [22, 20, 70, 56], "font_size": 8.0}]
json.dump(q, open(silent, "w"), indent=1)
buried = _render_panel(1, 1, manifest_path=silent)
check("a face hidden under a shape is named, with how much of it is gone",
      "of the face" in buried, buried[-260:])

q = json.load(open(silent, encoding="utf-8"))
q["pages"]["1"]["panels"]["1"]["face_boxes"] = [[62, 20, 80, 44]]
q["pages"]["1"]["panels"]["1"]["elements"] = [
    {"style": "speech", "text": "The ward is pulling, sister, and it will not wait.",
     "rect_pct": [30, 24, 66, 52], "font_size": 8.0}]
json.dump(q, open(silent, "w"), indent=1)
graze = _render_panel(1, 1, manifest_path=silent)
side = json.load(open(silent, encoding="utf-8"))["pages"]["1"]["panels"]["1"]["elements"][0]
check("a shape that clips only the edge of a face is left alone, because that is ordinary lettering",
      round(hide(side["placed_pct"], [62, 20, 80, 44]), 2) <= shapes.FACE_COVER_MAX
      and "of the face" not in graze,
      (round(hide(side["placed_pct"], [62, 20, 80, 44]), 2), graze[-200:]))


# ---- the rules file's numbers, enforced rather than quoted -----------------------------------------
# comic_rules.txt is the house reference (gutters, panels a page, words a bubble and a panel). The
# constants live in comic_shapes so the tools can act on them, and this check is what stops the two
# drifting apart: change the file and the suite says so.
rules = ROOT / "comic_rules.txt"
if rules.exists():
    body = rules.read_text(encoding="utf-8")
    bubbles = re.search(r"(\d+)\D*(\d+)\s*Words Max per Bubble", body)
    panel = re.search(r"(\d+)\D*(\d+)\s*Words Max per Panel", body)
    check("bubble and panel word caps come from comic_rules.txt, not from memory",
          bool(bubbles and panel)
          and (int(bubbles.group(1)), int(bubbles.group(2))) == shapes.WORDS_BUBBLE
          and (int(panel.group(1)), int(panel.group(2))) == shapes.WORDS_PANEL,
          (shapes.WORDS_BUBBLE, shapes.WORDS_PANEL, bool(bubbles), bool(panel)))
else:
    check("bubble and panel word caps are the published ones",
          shapes.WORDS_BUBBLE == (25, 35) and shapes.WORDS_PANEL == (50, 75),
          (shapes.WORDS_BUBBLE, shapes.WORDS_PANEL))

q = json.load(open(silent, encoding="utf-8"))
q["pages"]["1"]["panels"]["1"]["lines"] = []
q["pages"]["1"]["panels"]["1"]["face_boxes"] = []
q["pages"]["1"]["panels"]["1"]["elements"] = [
    {"style": "speech", "text": " ".join(f"word{i:02d}" for i in range(14)),
     "tail_tip_pct": [30, 70 + (i % 2) * 4], "font_size": 7.0} for i in range(6)]
json.dump(q, open(silent, "w"), indent=1)
many = _render_panel(1, 1, manifest_path=silent)
lots = json.load(open(silent, encoding="utf-8"))["pages"]["1"]["panels"]["1"]
check("a panel carrying more words than the rules allow asks for another panel, in words",
      lots.get("words", 0) > shapes.WORDS_PANEL[1] and "words in one panel" in (lots.get("split") or {}).get("reason", ""),
      (lots.get("words"), (lots.get("split") or {}).get("reason")))
check("and the split names which lines stay and which move on by word count",
      (lots.get("split") or {}).get("move") and sum(shapes.word_count(t) for t in lots["split"]["keep"])
      <= shapes.WORDS_PANEL[0], (lots.get("split") or {}).get("keep"))

q = json.load(open(silent, encoding="utf-8"))
q["pages"]["1"]["panels"]["1"]["elements"] = [
    {"style": "speech", "text": " ".join(f"word{i:02d}" for i in range(40)),
     "tail_tip_pct": [40, 70], "font_size": 7.0}]
json.dump(q, open(silent, "w"), indent=1)
single = _render_panel(1, 1, manifest_path=silent)
check("a bubble over the rules' word count is named as needing to be split in two",
      "word bubble is over the" in single, single[-240:])


# ---- the panel's paper decides what it can hold --------------------------------------------------
from tools.manifest_edit import promotion_gate  # noqa: E402
from tools.render_comic_page import _face_rects, _face_entry  # noqa: E402

wide_grid = [[1, 1], [2, 3]]
wide_plans = {
    "1": {"beat_type": "establishing", "story_beat": "Wide: the whole room", "dialogue_load": "light",
          "lines": ["CHAR_01: Fifteen words go into this line so the count has something to count."]},
    "2": {"beat_type": "action_beat", "story_beat": "Quin's back, not turning", "dialogue_load": "light",
          "lines": ["CHAR_02: Neither."]},
    "3": {"beat_type": "action_beat", "story_beat": "The lamp goes out", "dialogue_load": "light",
          "lines": []},
}
plan_msg = plan_comic_page(18, wide_grid, wide_plans, page_goal="Room", manifest_path=MF)
pp = json.load(open(MF, encoding="utf-8"))["pages"]["18"]["panels"]
check("dialogue written into the plan is measured while it is still free to change",
      pp["1"].get("words", 0) > 0 and pp["1"].get("speakers") == 1,
      (pp["1"].get("words"), pp["1"].get("speakers")))
check("a panel records how big it prints, in the same terms its box is written in",
      pp["1"]["print_in"] == [round((pp["1"]["pdf_rect"][2] - pp["1"]["pdf_rect"][0]) / 72, 2),
                              round((pp["1"]["pdf_rect"][3] - pp["1"]["pdf_rect"][1]) / 72, 2)],
      pp["1"].get("print_in"))
check("the drawing is sized by the paper it prints on, not by one long side for every panel",
      max(pp["1"]["recommended_px"]) > max(pp["2"]["recommended_px"])
      and _area(pp["1"]["recommended_px"]) > 1.3 * _area(pp["1"]["frame_px"])
      and _area(pp["2"]["recommended_px"]) > 1.3 * _area(pp["2"]["frame_px"]),
      {k: (pp[k]["frame_px"], pp[k]["recommended_px"]) for k in ("1", "2")})
check("a smaller panel is told its word budget is smaller before anyone draws it",
      pp["2"]["word_budget"] < pp["1"]["word_budget"] == shapes.WORDS_PANEL[1],
      (pp["1"]["word_budget"], pp["2"]["word_budget"]))

tiny = {str(i): {"beat_type": "action_beat", "story_beat": "x", "dialogue_load": "light",
                 "lines": ["CHAR_01: one two", "CHAR_02: three four", "CHAR_01: five six"]}
        for i in range(1, 13)}
rej = plan_comic_page(19, [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12]], tiny,
                      page_goal="Tiny", manifest_path=MF)
check("an exchange in a panel too small to hold it is rejected before anyone draws, in inches",
      rej.startswith("Layout Rejected") and "in²" in rej and "2 speakers" in rej, rej[:200])

# ---- an issue keeps its page shapes varied: the rules are counted across pages ---------------------
from tools.plan_comic_page import grid_shape  # noqa: E402

check("a page's shape ignores what its panels are numbered",
      grid_shape([[1, 1], [2, 2], [3, 3]]) == grid_shape([[9, 9], [4, 4], [6, 6]])
      and grid_shape([[1, 1], [2, 2], [3, 3]]) != grid_shape([[1, 2], [3, 4], [5, 6]]),
      (grid_shape([[1, 1], [2, 2], [3, 3]]), grid_shape([[1, 2], [3, 4], [5, 6]])))

bands = {str(i): {"beat_type": "action_beat", "story_beat": "x", "dialogue_load": "light"}
         for i in range(1, 4)}
plan_comic_page(30, [[9, 9], [4, 4], [6, 6]], {str(i): bands["3"] for i in (9, 4, 6)},
                page_goal="Bands", manifest_path=MF)
again = plan_comic_page(31, [[1, 1], [2, 2], [3, 3]], bands, page_goal="Bands again", manifest_path=MF)
check("a page shaped like one already planned is planned anyway and says which",
      "same page shape as page 30" in again and "1,1 | 2,2 | 3,3" in again, again[:400])
other = plan_comic_page(32, [[1, 2, 3], [4, 5, 6]],
                        {str(i): {"beat_type": "action_beat", "story_beat": "x", "dialogue_load": "light"}
                         for i in range(1, 7)}, page_goal="Six-up", manifest_path=MF)
check("a page with a different rhythm gets no lecture about it",
      "same page shape" not in other, other[:400])
check("nothing is repeated by accident: the note counts every page, not just the last",
      "same page shape as page 30 and page 31" in plan_comic_page(
          33, [[1, 1], [2, 2], [3, 3]], bands, page_goal="Third time", manifest_path=MF), "")
thin = plan_comic_page(34, [[1, 1], [2, 2]], {str(i): {"beat_type": "action_beat",
                                                       "story_beat": "x", "dialogue_load": "light"}
                                              for i in range(1, 3)},
                       page_goal="Two panels", manifest_path=MF)
check("a page thinner than the rules' 4 to 6 panels says so and quotes the rule",
      "2 panels on the page" in thin and "comic_rules.txt" in thin, thin[:400])
crowded = plan_comic_page(35, [[1, 2, 3], [4, 5, 6], [7, 8, 9], [10, 11, 12]],
                          {str(i): {"beat_type": "action_beat", "story_beat": "x",
                                    "dialogue_load": "light"} for i in range(1, 13)},
                          page_goal="Twelve", manifest_path=MF)
check("and so does a page that crams the bubble", "12 panels on the page" in crowded, crowded[:400])
heavy6 = plan_comic_page(36, [[1, 2, 3], [4, 5, 6]],
                         {str(i): {"beat_type": "dialogue_closeup", "story_beat": "x",
                                   "dialogue_load": "heavy"} for i in range(1, 7)},
                         page_goal="Six heavy", manifest_path=MF)
check("an advisory about a panel's size reaches the planner instead of being collected and dropped",
      "Worth knowing" in heavy6 and "two people talking wants" in heavy6, heavy6[-300:])
check("a page planned as a splash is not told to vary its shape",
      "same page shape" not in plan_comic_page(37, [[1]], {"1": {"beat_type": "cover_splash",
                                                                "story_beat": "x",
                                                                "dialogue_load": "none"}},
                                               page_goal="Splash", manifest_path=MF, full_bleed=True), "")

gate_page = json.loads(json.dumps(json.load(open(MF, encoding="utf-8"))["pages"]["12"]["panels"]["1"]))
gate_page["baked_text"] = ""
json.dump({**json.load(open(MF, encoding="utf-8")),
           "pages": {**json.load(open(MF, encoding="utf-8"))["pages"],
                     "21": {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [],
                            "panels": {"1": gate_page}}}},
          open(MF, "w", encoding="utf-8"), indent=2)
where = "pages.21.panels.1.baked_text"
check("a panel cannot be called finished until someone has looked for lettering drawn into the art",
      "baked_text" in promotion_gate("pages/page_21_panel_01_final.jpg", MF),
      promotion_gate("pages/page_21_panel_01_final.jpg", MF)[:120])
edit_manifest(where, "clean", manifest_path=MF)
check("and a clean answer lets it through, while nothing else about the workspace is touched",
      promotion_gate("pages/page_21_panel_01_final.jpg", MF) == ""
      and promotion_gate("refs/char_01.jpg", MF) == "",
      (promotion_gate("pages/page_21_panel_01_final.jpg", MF),))
edit_manifest(where, "empty balloon at the left, gibberish at the right", manifest_path=MF)
check("an answer that reports drawn-in balloons says how to fix it instead of letting it through",
      "edit pass" in promotion_gate("pages/page_21_panel_01_final.jpg", MF),
      promotion_gate("pages/page_21_panel_01_final.jpg", MF)[:160])

check("a head turned away from the reader is recorded as not a face, so lettering stops guarding it",
      len(_face_rects({"face_boxes": [[30, 8, 60, 40], "48, 12, 74, 40, back"]}, 0, 0, 200, 300)) == 1,
      _face_rects({"face_boxes": [[30, 8, 60, 40], "48, 12, 74, 40, back"]}, 0, 0, 200, 300))


# ---- a tail has to make the speaker obvious, which is not the same as hitting the mouth --------
FACE_A = fitz.Rect(0.36 * 208, 0.08 * 165, 0.62 * 208, 0.34 * 165)   # centred at 49, 21
FACE_B = fitz.Rect(0.12 * 208, 0.56 * 165, 0.38 * 208, 0.82 * 165)   # centred at 25, 69
check("a tail that stops beside a head is plainly that person's, however short it is",
      shapes.tail_aim([52, 26], [40, 4, 66, 18], [FACE_A], 208, 165)[0] == "",
      shapes.tail_aim([52, 26], [40, 4, 66, 18], [FACE_A], 208, 165))
check("a tail that ends pointing into empty air with the head behind the bubble is named",
      shapes.tail_aim([95, 90], [70, 70, 96, 88], [FACE_A], 208, 165)[0] == "away",
      shapes.tail_aim([95, 90], [70, 70, 96, 88], [FACE_A], 208, 165))
check("a tail that ends in the strip between two heads is named as belonging to either of them",
      shapes.tail_aim([38, 46], [30, 30, 52, 44], [FACE_A, FACE_B], 208, 165)[0] == "shared",
      shapes.tail_aim([38, 46], [30, 30, 52, 44], [FACE_A, FACE_B], 208, 165))
check("a tail that runs past someone's shoulder is still their line",
      shapes.tail_aim([60, 35], [10, 2, 36, 16], [FACE_A], 208, 165)[0] == "",
      shapes.tail_aim([60, 35], [10, 2, 36, 16], [FACE_A], 208, 165))

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["22"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "dialogue_closeup", "story_beat": "x", "dialogue_load": "light",
    "pdf_rect": [24.0, 24.0, 232.0, 189.0], "border": True, "final_image": "gray_a.png",
    "frame_px": [429, 341], "recommended_px": [429, 341],
    "cast": [], "face_boxes": [[36, 8, 62, 34], [12, 56, 38, 82]], "qc_flags": [], "baked_text": "clean",
    "lines": [],
    "elements": [{"style": "speech", "speaker": "CHAR_01", "text": "Hold the lamp.",
                  "tail_tip_pct": [52, 26], "font_size": 10.5}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out22 = _render_panel(22, 1, manifest_path=MF)
check("a panel lettered with a tail beside the head gets no tail note at all",
      "points at nobody" not in out22 and "ends between the heads" not in out22,
      out22[-260:])

fresh = json.load(open(MF, encoding="utf-8"))
fresh["pages"]["22"]["panels"]["1"]["elements"][0]["tail_tip_pct"] = [95, 92]
json.dump(fresh, open(MF, "w", encoding="utf-8"), indent=2)
out22a = _render_panel(22, 1, manifest_path=MF)
check("a tail pointing at nobody names the nearest head's own coordinates",
      "points at nobody" in out22a and "the nearest head is at" in out22a, out22a[-300:])

fresh = json.load(open(MF, encoding="utf-8"))
p22 = fresh["pages"]["22"]["panels"]["1"]
p22["elements"][0]["tail_tip_pct"] = [49, 30]
p22["elements"].append({"style": "speech", "speaker": "CHAR_01", "text": "Both of these are mine.",
                        "tail_tip_pct": [25, 78], "font_size": 10.5})
json.dump(fresh, open(MF, "w", encoding="utf-8"), indent=2)
out22b = _render_panel(22, 1, manifest_path=MF)
check("two bubbles by one speaker ending at two different heads is named as one head",
      "different heads" in out22b, out22b[-300:])

fresh = json.load(open(MF, encoding="utf-8"))
p22 = fresh["pages"]["22"]["panels"]["1"]
p22["elements"] = [p22["elements"][0]]
p22["qc_flags"] = ["upper bubble tail must be re-aimed to the mouth (lettering fix)"]
json.dump(fresh, open(MF, "w", encoding="utf-8"), indent=2)
out22c = render_comic_page(22, manifest_path=MF)
check("a qc flag that names a lettering fix is sent back as the letterer's, with the way to close it",
      "delete" in out22c and "not a drawing" in out22c, out22c[-320:])


# ---- dialogue is measured when it is written, not only when the page was planned -----------------
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["23"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "dialogue_closeup", "story_beat": "x", "dialogue_load": "heavy",
    "pdf_rect": [24.0, 24.0, 159.0, 246.0], "border": True, "lines": [], "elements": [],
    "words": 0, "speakers": 0, "word_budget": 0, "dialogue_need": 0.0, "face_boxes": [],
    "qc_flags": [], "baked_text": ""}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out23 = edit_manifest("pages.23.panels.1.lines.-",
                     '{"speaker": "CHAR_01", "kind": "speech", "text": "' + " ".join(["word"] * 60) + '"}')
p23 = json.load(open(MF, encoding="utf-8"))["pages"]["23"]["panels"]["1"]
check("writing dialogue into a planned panel measures it there instead of leaving the plan's zeros",
      "printed size" in out23 and p23["words"] == 60 and p23["speakers"] == 1, out23[-300:])
check("the measurement says what the panel holds, in inches, so the fix is obvious",
      "in²" in out23 and "holds about" in out23, out23[-300:])
out23b = edit_manifest("pages.23.panels.1.lines", "[]")
check("a panel whose lines are cleared stops claiming words it no longer has",
      json.load(open(MF, encoding="utf-8"))["pages"]["23"]["panels"]["1"]["words"] == 0, out23b[-200:])

# ---- set dressing is not lettering, and the refusal has to be actionable in one line --------------
fresh = json.load(open(MF, encoding="utf-8"))
fresh["pages"]["23"]["panels"]["1"]["baked_text"] = "rune markings carved into the walls"
json.dump(fresh, open(MF, "w", encoding="utf-8"), indent=2)
check("marks that belong to the setting promote without an edit pass painted over them",
      promotion_gate("pages/page_23_panel_01_final.jpg", MF) == "",
      promotion_gate("pages/page_23_panel_01_final.jpg", MF))
fresh = json.load(open(MF, encoding="utf-8"))
fresh["pages"]["23"]["panels"]["1"]["baked_text"] = "empty speech balloon at the left"
json.dump(fresh, open(MF, "w", encoding="utf-8"), indent=2)
gate23 = promotion_gate("pages/page_23_panel_01_final.jpg", MF)
check("a balloon that is actually lettering is still refused, and offered the one edit that fixes it",
      gate23.startswith("BLOCKED") and "edit pass" in gate23, gate23[:120])
fresh = json.load(open(MF, encoding="utf-8"))
fresh["pages"]["23"]["panels"]["1"]["baked_text"] = ""
json.dump(fresh, open(MF, "w", encoding="utf-8"), indent=2)
gate23b = promotion_gate("pages/page_23_panel_01_final.jpg", MF)
check("a refusal with no answer reads as one instruction the agent can act on immediately",
      'edit_manifest("pages.23.panels.1.baked_text", "clean")' in gate23b and len(gate23b) < 480,
      gate23b[:200])

# ---- an agent told to record something must be holding the tool that records it -------------------
_src = (ROOT / "comic_orchestrator.py").read_text(encoding="utf-8")
_toollists = re.findall(r"tools=\[([^\]]*)\]", _src)
check("every role the skills tell to write state is actually given edit_manifest",
      len(_toollists) == 4 and all("manifest_tools" in t for t in _toollists), _toollists)
check("and every role the skills tell to write something down is given the pen",
      all("discovery_tools" in t for t in _toollists), _toollists)

# ---- a face box written as text is still a face box -----------------------------------------------
check("a face box left as a comma string by edit_manifest parses to its four numbers",
      _face_entry("63, 10, 70.6, 23.2") == [63.0, 10.0, 70.6, 23.2], _face_entry("63, 10, 70.6, 23.2"))
check("and the one with a word on the end keeps both its numbers and its flag",
      _face_entry("40.9, 32.3, 45.9, 44.4, back") == [40.9, 32.3, 45.9, 44.4, "back"],
      _face_entry("40.9, 32.3, 45.9, 44.4, back"))
check("a panel whose faces are all text keeps the face and drops the back of the head",
      len(_face_rects({"face_boxes": ["63, 10, 70.6, 23.2", "40.9, 32.3, 45.9, 44.4, back"]},
                      0, 0, 208, 165)) == 1,
      _face_rects({"face_boxes": ["63, 10, 70.6, 23.2", "40.9, 32.3, 45.9, 44.4, back"]}, 0, 0, 208, 165))

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["24"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "dialogue_closeup", "story_beat": "x", "dialogue_load": "light",
    "pdf_rect": [24.0, 24.0, 232.0, 189.0], "border": True, "final_image": "gray_a.png",
    "frame_px": [429, 341], "recommended_px": [429, 341], "work_px": [640, 510],
    "frame_win_pct": [10.0, 10.0, 90.0, 90.0], "cast": [], "qc_flags": [], "baked_text": "clean",
    "face_boxes": ["36, 8, 62, 34", "12, 56, 38, 82, back"], "lines": [],
    "elements": [{"style": "speech", "speaker": "CHAR_01", "text": "Hold the lamp.",
                  "tail_tip_pct": [52, 26], "font_size": 10.5}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out24 = _render_panel(24, 1, manifest_path=MF)
check("text face boxes on a slid frame render instead of raising str / float",
      "Rendered" in out24 and "TypeError" not in out24, out24[-260:])

# ---- the tool can see which parts of a drawing are flat ------------------------------------------
# Everything else about placement comes from `face_boxes`, which knows where the heads are and nothing
# about the wall behind them. A busy half-panel is the only way to test the difference.
busy = np.full((341, 429, 3), 190, np.uint8)
busy[:, :214] = (np.random.default_rng(7).integers(0, 256, (341, 214, 3))).astype(np.uint8)
cv2.imwrite("busy_left.png", busy)
grid_ink = art_ink("busy_left.png")
loud_half = sum(sum(row[:4]) for row in grid_ink) / 64.0
flat_half = sum(sum(row[-4:]) for row in grid_ink) / 64.0
check("a packed half of a drawing reads as busy and a flat half as quiet",
      loud_half > 4 * flat_half, (round(loud_half, 3), round(flat_half, 3)))
check("art that was never drawn does not stop the render, it just says nothing",
      art_ink("no_such_panel.jpg") == [], art_ink("no_such_panel.jpg"))
check("the map is read off the frame window, not the whole drawing",
      region_ink(grid_ink, fitz.Rect(0, 0, 100, 341), fitz.Rect(0, 0, 429, 341)) >
      region_ink(grid_ink, fitz.Rect(329, 0, 429, 341), fitz.Rect(0, 0, 429, 341)), "")

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["25"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "establishing", "story_beat": "x", "dialogue_load": "light",
    "pdf_rect": [24.0, 24.0, 232.0, 189.0], "border": True, "final_image": "busy_left.png",
    "frame_px": [429, 341], "recommended_px": [429, 341], "cast": [], "qc_flags": [],
    "baked_text": "clean", "face_boxes": [], "lines": [],
    "elements": [{"style": "caption", "text": "THE PARTS OF A ROOM", "corner": "top-left",
                  "font_size": 10}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out25 = _render_panel(25, 1, manifest_path=MF)
box25 = json.load(open(MF, encoding="utf-8"))["pages"]["25"]["panels"]["1"]["elements"][0]
check("a caption written into busy art moves onto the flat art beside it",
      (box25["placed_pct"][0] + box25["placed_pct"][2]) / 2 > 50, box25["placed_pct"])
check("and it says so, because the author is the only one who can settle it for good",
      "flatter art at" in out25, out25[-300:])

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["25"]["panels"]["1"]["final_image"] = "gray_a.png"
data["pages"]["25"]["panels"]["1"]["elements"][0]["placed_pct"] = None
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out25b = _render_panel(25, 1, manifest_path=MF)
box25b = json.load(open(MF, encoding="utf-8"))["pages"]["25"]["panels"]["1"]["elements"][0]
check("flat art leaves an authored corner exactly where it was written",
      "flatter art at" not in out25b and box25b["placed_pct"][0] < 12, box25b["placed_pct"])

# A bubble already forced to slide takes the flat of two slots the same distance away - a tie-break,
# never a reason to move further.
flat_grid = [[0.0 if x >= 8 else 1.0 for x in range(16)] for _ in range(16)]
neighbour = fitz.Rect(178, 32, 202, 88)   # straddles the bubble's own middle: both escapes are equal
quiet = shapes.resolve_collisions(fitz.Rect(150, 40, 230, 80), (), [neighbour],
                                  fitz.Rect(0, 0, 429, 341), margin=6.0, ink=flat_grid)
loud = shapes.resolve_collisions(fitz.Rect(150, 40, 230, 80), (), [neighbour],
                                 fitz.Rect(0, 0, 429, 341), margin=6.0)
def _ring(r):  # how far the search had to reach: the ring it landed in, not the diagonal it travelled
    return max(abs(r.x0 - 150), abs(r.y0 - 40))


# ---- a bubble's type is lettered as a diamond: short, longest, short -------------------------------
COPY = ("Every single shape, bubble, and SFX curve is pure vector PDF drawn at print resolution",
        "Hold the lamp steady while I read the lock, and do not breathe on it",
        "Two authored lines stay two shapes\nbecause the break is a breath",
        "Short one")


def _shape_breaks_rules():
    """Every promise the shaping makes, checked across widths and kinds of copy: it may move breaks
    and pay one line, and nothing else - not the words, not their order, not an authored break, and
    never a line wider than the wrap width it was handed."""
    bad = []
    for w in (90.0, 120.0, 150.0, 190.0, 240.0):
        for t in COPY:
            plain = shapes.wrap_keeping_breaks(t, w, None, "helv", 10.5).splitlines()
            shaped = shapes.diamond_shape(t, w, None, "helv", 10.5).splitlines()
            if " ".join(" ".join(plain).split()) != " ".join(" ".join(shaped).split()):
                bad.append(("words or their order changed", w, t))
            if len(shaped) > len(plain) + 1:
                bad.append(("more than one line paid for the shape", w, t, len(plain), len(shaped)))
            if any(shapes.text_width(ln, 10.5, None, "helv") > w + 0.01 for ln in shaped):
                bad.append(("a line set wider than the wrap width", w, t))
            if len(shaped) < t.count("\n") + 1:
                bad.append(("an authored break was joined", w, t))
    return bad


check("shaping moves breaks and nothing else - same words, never wider, one line at most",
      not _shape_breaks_rules(), _shape_breaks_rules())
mid = shapes.diamond_shape(COPY[0], 190.0, None, "helv", 10.5).splitlines()
w3 = [shapes.text_width(ln, 10.5, None, "helv") for ln in mid]
check("dialogue is set as a diamond: longest line inside the block, both ends shorter",
      shapes.peaked(w3), [round(v) for v in w3])
check("an authored break stays a break - the shape is built inside each line, never across one",
      shapes.diamond_shape("Two authored lines stay two shapes and never join\n"
                           "because the break the writer set is a breath", 150.0, None, "helv",
                           10.5).count("\n") >= 1, "")

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["26"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "dialogue", "story_beat": "x", "dialogue_load": "heavy",
    "pdf_rect": [24.0, 24.0, 453.0, 240.0], "border": True, "final_image": "gray_a.png",
    "frame_px": [429, 341], "recommended_px": [429, 341], "cast": [], "qc_flags": [],
    "baked_text": "clean", "face_boxes": [], "lines": [],
    "elements": [
        {"style": "speech", "text": "Every single shape, bubble and sound effect on this page is drawn "
                                    "as vectors at print resolution, and none of it is baked into art",
         "tail_tip_pct": [50, 78], "font_size": 12.0},
        {"style": "caption", "text": "THE ARCHIVE ROOM, THIRD FLOOR, JUST BEFORE THE LIGHTS WENT",
         "corner": "top-left", "font_size": 9.0}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
_render_panel(26, 1, manifest_path=MF)


def drawn_rows(pdf, box):
    """The widths of the lines of type actually drawn inside `box`, top to bottom."""
    with fitz.open(pdf) as d:
        rows = {}
        for blk in d[0].get_text("dict")["blocks"]:
            for ln in blk.get("lines", []):
                x0, y0, x1, y1 = ln["bbox"]
                if box.contains(fitz.Rect(x0, y0, x1, y1)):
                    rows[round(y0, 1)] = x1 - x0
    return [w for _, w in sorted(rows.items())]


els = json.load(open(MF, encoding="utf-8"))["pages"]["26"]["panels"]["1"]["elements"]
PAGE = (429.0, 216.0)   # the panel's own page: placed_pct is a percentage of THIS, not of pdf_rect


def pct_box(p):
    """The box the render reported, in the panel page's points, grown by the shape's padding so the
    type drawn just inside its walls counts as belonging to it."""
    return fitz.Rect(p[0] / 100 * PAGE[0] - 14.0, p[1] / 100 * PAGE[1] - 14.0,
                     p[2] / 100 * PAGE[0] + 14.0, p[3] / 100 * PAGE[1] + 14.0)


said = drawn_rows("pages/page_26_panel_01.pdf", pct_box(els[0]["placed_pct"]))
told = drawn_rows("pages/page_26_panel_01.pdf", pct_box(els[1]["placed_pct"]))
check("a bubble drawn on the page is a diamond, not a brick with one word left at the bottom",
      len(said) >= 3 and shapes.peaked(said), [round(v) for v in said])
check("a narrator box is still a block of type - the shape belongs to bubbles, not captions",
      told and told[0] >= max(told) * 0.98, [round(v) for v in told])


check("a bubble that has to slide picks the flat side of the panel it was already reaching",
      region_ink(flat_grid, quiet, fitz.Rect(0, 0, 429, 341)) <
      region_ink(flat_grid, loud, fitz.Rect(0, 0, 429, 341)), (tuple(quiet), tuple(loud)))
check("and it slides exactly as far either way - quietness is never worth extra distance",
      _ring(quiet) == _ring(loud), (_ring(quiet), _ring(loud)))

# ---- show_bleed: the whole drawing with the frame ruled in, which is how a frame gets slid --------
from PIL import Image  # noqa: E402
from tools.render_comic_panel import MAX_PREVIEW_PX  # noqa: E402

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["27"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "establishing", "story_beat": "x", "dialogue_load": "none",
    "pdf_rect": [24.0, 24.0, 54.0, 222.7], "border": True, "final_image": "gray_a.png",
    "frame_px": [429, 341], "recommended_px": [429, 341], "frame_win_pct": [0.0, 0.0, 12.0, 100.0],
    "cast": [], "qc_flags": [], "baked_text": "clean", "face_boxes": [], "lines": [], "elements": []}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
bleed_msg = _render_panel(27, 1, manifest_path=MF, show_bleed=True)
shot = os.path.join(BOX, "pages", "page_27_panel_01_bleed.png")
check("show_bleed hands back the picture instead of erroring out on the raster",
      os.path.exists(shot) and not bleed_msg.startswith("Error"), (bleed_msg[:200], shot))
with Image.open(shot) as im:
    check("and it is the WHOLE drawing with the frame ruled in, not just the frame",
          abs(im.size[0] / im.size[1] - 429 / 341) < 0.02, im.size)
    check("and no frame sliver can ask MuPDF for a raster it will refuse to make",
          max(im.size) <= MAX_PREVIEW_PX, (im.size, MAX_PREVIEW_PX))

# ---- neither a character nor a line is owed to a panel: the story hands them out --------------------
quiet_plans = {
    "1": {"beat_type": "establishing", "story_beat": "The room, nobody in it", "dialogue_load": "none",
          "lines": []},
    "2": {"beat_type": "action_beat", "story_beat": "A hand finds the latch", "dialogue_load": "none",
          "lines": []},
    "3": {"beat_type": "dialogue_closeup", "story_beat": "She says the thing at last",
          "dialogue_load": "light", "lines": ["CHAR_01: It was never locked against you."]},
}
quiet = plan_comic_page(38, [[1, 1], [2, 3]], quiet_plans, page_goal="Quiet", manifest_path=MF)
q38 = json.load(open(MF, encoding="utf-8"))["pages"]["38"]["panels"]
check("a silent panel is a planned panel: no cast nag, no lettering nag, no verdict",
      q38["1"]["cast"] == [] and q38["2"]["cast"] == [] and q38["3"]["cast"] == ["CHAR_01"]
      and "not in its `cast`" not in quiet and "carry words" not in quiet,
      (quiet[:200], {k: v["cast"] for k, v in q38.items()}))
loud = plan_comic_page(39, [[1, 2], [3, 4], [5, 5]],
                       {str(i): {"beat_type": "dialogue_closeup", "story_beat": "x",
                                 "dialogue_load": "light",
                                 "lines": ["CHAR_01: every panel on this page has words in it."]}
                        for i in range(1, 6)}, page_goal="All talk", manifest_path=MF)
check("a page that gives every panel words says so once and still plans the page",
      "all 5 panels of the page carry words" in loud and not loud.startswith("Layout Rejected"),
      loud[:300])
check("a speaker named in the plan is on the panel's cast without being asked",
      json.load(open(MF, encoding="utf-8"))["pages"]["39"]["panels"]["1"]["cast"] == ["CHAR_01"], "")

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["40"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "establishing", "story_beat": "x", "dialogue_load": "none",
    "pdf_rect": [24.0, 24.0, 232.0, 189.0], "border": True, "final_image": "gray_a.png",
    "frame_px": [429, 341], "recommended_px": [429, 341], "cast": [], "qc_flags": [],
    "baked_text": "clean", "face_boxes": [], "lines": [], "elements": [],
    "words": 0, "speakers": 0, "word_budget": 0, "dialogue_need": 0.0}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
wrote = edit_manifest("pages.40.panels.1.lines.-",
                      '{"speaker": "CHAR_07", "kind": "speech", "text": "Two people are in this room'
                      ' and the list the artist was given knows only one of them."}', manifest_path=MF)
check("a line written for a character the panel does not list names her and gives the one fix",
      "CHAR_07" in wrote and "not in its `cast`" in wrote and "panels.1.cast" in wrote, wrote[:400])
check("and it says the panel was planned for a different amount of talk than it is getting",
      "dialogue_load: none" in wrote, wrote[:400])
edit_manifest("pages.40.panels.1.cast", "CHAR_07", manifest_path=MF)
again = edit_manifest("pages.40.panels.1.lines.-",
                      '{"speaker": "CHAR_07", "kind": "speech", "text": "Now she is on the list.'
                      ' Nobody needs to be told twice."}', manifest_path=MF)
check("once she is on the list, nothing is said about it again",
      "not in its `cast`" not in again, again[:400])

# ...and data that went stale between two edits, which no single write would ever have reported.
from tools.manifest_edit import show_manifest  # noqa: E402
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["41"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "dialogue_closeup", "story_beat": "x", "dialogue_load": "light",
    "pdf_rect": [24.0, 24.0, 232.0, 189.0], "border": True, "final_image": "gray_a.png",
    "frame_px": [429, 341], "recommended_px": [429, 341], "cast": [], "qc_flags": [],
    "baked_text": "clean", "face_boxes": [], "elements": [],
    "lines": [{"speaker": "CHAR_08", "kind": "speech", "text": "Written before the cast was written."}],
    "words": 6, "speakers": 1, "word_budget": 40, "dialogue_need": 0.2}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
seen = show_manifest("pages.41", manifest_path=MF)
check("a page whose data went stale between two edits says so when it is reviewed",
      "CHAR_08" in seen and "pages.41.panels.1.cast" in seen, seen[-300:])
check("and the manifest says it when the whole book is reviewed, not only its own page",
      "Worth knowing" in show_manifest("", manifest_path=MF), "")
edit_manifest("pages.41.panels.1.cast", "CHAR_08", manifest_path=MF)
check("a reviewed page with nothing wrong about it says nothing",
      "Worth knowing" not in show_manifest("pages.41", manifest_path=MF), "")

# ---- what earlier runs learned reaches the next run without anyone asking -------------------------
from tools import discoveries as disc

check("the lessons live in a store of their own, not in the file the book is reviewed in",
      disc.DB_PATH == BOX / "learnings.db", disc.DB_PATH)
check("only the four jobs an agent can be doing get a shelf",
      disc.ROLES == ("page_layout", "illustrator", "letterer", "director"), disc.ROLES)
check("a note has to carry a move, so a shrug is refused",
      "Nothing written" in disc.record("letterer", "tails are hard"))
check("and a job that does not exist is refused rather than filed under guess",
      "Not written" in disc.record("artist", "x" * 40))
check("a real note is taken and says where it will turn up", "Noted as letterer" in disc.record(
    "letterer", "An upward bubble on a head that fills the frame drags its tail down the face; set "
                "direction below instead of nudging the tip", situation="close-up, torchlight",
    tags="bubble, tail, face, tight"))
check("what another job learned stays off your screen",
      disc.discoveries_for("director", ["assembly", "pdf"]) == "")
tight_note = disc.discoveries_for("letterer", ["bubble", "tail", "face", "tight"])
check("the note reaches the call it applies to, with the situation that produced it",
      "drags its tail" in tight_note and "(close-up, torchlight)" in tight_note, tight_note)
check("and it is counted, so a lesson that never helps anyone is at least visible as one",
      "seen 1x" in disc.discoveries_for("letterer", ["bubble"]))
twice = disc.record("letterer", "An upward bubble on a head that fills the frame drags its tail down "
                               "the face; set direction below instead of nudging the tip",
                    tags="bubble, tail, face, tight")
with disc._db() as con:
    shelf = con.execute("SELECT count(*) FROM discoveries WHERE role='letterer'").fetchone()[0]
check("saying a thing twice is not knowing it twice", "Already on record" in twice and shelf == 1, twice)
disc.record("letterer", "A second bubble in a two-hander sits below the opener so the order reads",
            tags="bubble, two_hander")
both = disc.discoveries_for("letterer", ["bubble", "two_hander"])
check("both stand, newest first", both.index("second bubble") < both.index("drags its tail"), both)
check("a note tagged for other work still arrives, under a heading that admits it is not tagged for this",
      "nothing here is tagged" in disc.discoveries_for("letterer", ["marbles"]))
check("a panel says out loud what kind of work it is, which is what picks the notes it gets",
      {"bubble", "tail", "face", "tight", "two_hander", "closeup"} <= set(disc.panel_tokens(
          {"elements": [{"style": "speech"}], "cast": ["CHAR_01", "CHAR_02"], "face_boxes": [[1, 2, 3, 4]],
           "lettering_frac": 0.5, "beat_type": "dialogue_closeup"})), disc.panel_tokens({}))
check("a bubble grid and a story file are two different conversations",
      "drags its tail" in disc.lessons_for_path("pages/page_01_panel_01_grid.png")
      and disc.lessons_for_path("story.md") == "", disc.lessons_for_path("refs/char_01.jpg"))
keep, disc.DB_PATH = disc.DB_PATH, ROOT / "definitely" / "not" / "here.db"
check("a store that cannot be read costs a block of text, never a render",
      disc.discoveries_for("letterer", ["bubble"]) == ""
      and "Not written" in disc.record("letterer", "the run carries on whatever the store does"), "")
disc.DB_PATH = keep
check("and the whole shelf is readable when someone asks whether this keeps happening",
      "drags its tail" in str(disc.show_discoveries("letterer")), "")

disc.record("page_layout", "Never plan the same page shape two pages running", tags="grid, rhythm")
notes42 = plan_comic_page(42, [[1, 2, 3], [4, 5, 6]],
                          {str(i): {"beat_type": "action_beat", "story_beat": "x",
                                    "dialogue_load": "light"} for i in range(1, 7)},
                          page_goal="Lessons", manifest_path=MF)
check("a page being planned arrives with what layout already knows about pages like it",
      "same page shape two pages running" in notes42, notes42[-400:])
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["43"] = {"page_goal": "g", "grid_matrix": [[1, 2]], "page_elements": [], "panels": {
    "1": {"beat_type": "dialogue_closeup", "story_beat": "x", "dialogue_load": "heavy",
          "pdf_rect": [24.0, 24.0, 232.0, 189.0], "border": True, "final_image": "gray_a.png",
          "frame_px": [429, 341], "recommended_px": [429, 341], "work_px": [640, 510],
          "frame_win_pct": [10.0, 10.0, 90.0, 90.0], "cast": ["CHAR_01", "CHAR_02"], "qc_flags": [],
          "baked_text": "clean", "face_boxes": ["36, 8, 62, 34"],
          "lines": [{"speaker": "CHAR_01", "kind": "speech", "text": "Hold the lamp."},
                    {"speaker": "CHAR_02", "kind": "speech", "text": "Not yet."}],
          "elements": [{"style": "speech", "speaker": "CHAR_01", "text": "Hold the lamp.",
                        "tail_tip_pct": [52, 26]},
                       {"style": "speech", "speaker": "CHAR_02", "text": "Not yet.",
                        "tail_tip_pct": [30, 70]}]}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
out43 = _render_panel(43, 1, manifest_path=MF)
check("a panel being lettered arrives with what lettering already knows about panels like it",
      "below the opener" in out43 and "Rendered" in out43, out43[-400:])

# ---- a drawing that grew a second person cannot be called finished --------------------------------
data = json.load(open(MF, encoding="utf-8"))
data["characters"] = {"CHAR_01": {"name": "Alora"}, "CHAR_02": {"name": "Quin"}}
data["pages"]["44"] = {"page_goal": "g", "grid_matrix": [[1, 2]], "page_elements": [], "panels": {
    "1": {"beat_type": "dialogue_closeup", "story_beat": "Alora alone", "dialogue_load": "single",
          "pdf_rect": [24.0, 24.0, 232.0, 189.0], "final_image": "gray_a.png", "frame_px": [429, 341],
          "recommended_px": [429, 341], "cast": ["CHAR_01"], "qc_flags": [], "baked_text": "clean",
          "face_boxes": ["40, 8, 66, 38"], "lines": [{"speaker": "CHAR_01", "kind": "speech",
                                                      "text": "Still here."}], "elements": []},
    "2": {"beat_type": "establishing", "story_beat": "The room, twice over", "dialogue_load": "none",
          "pdf_rect": [244.0, 24.0, 453.0, 189.0], "final_image": "gray_b.png",
          "frame_px": [429, 341], "recommended_px": [429, 341], "cast": ["CHAR_01"],
          "qc_flags": [], "baked_text": "clean",
          "face_boxes": ["30, 10, 52, 34", "60, 12, 82, 36"], "lines": [], "elements": []}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
gate44 = promotion_gate("pages/page_44_panel_02_final.jpg", MF)
check("a panel drawn with two heads for a one-name cast is not promotable, and says which is wrong",
      "BLOCKED" not in gate44 and "2 heads recorded for a cast of 1" in gate44
      and "extra_figures" in gate44, gate44)
check("the count agrees silently when the panel has the people it asked for",
      promotion_gate("pages/page_44_panel_01_final.jpg", MF) == "")
check("and the disagreement is still on the page for anyone who reviews it",
      "2 heads recorded for a cast of 1" in show_manifest("pages.44", manifest_path=MF), "")
data["pages"]["44"]["panels"]["2"]["extra_figures"] = "a second Alora, asleep on the bench"
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
check("a crowd that is not cast is data, and one sentence of it settles the count",
      promotion_gate("pages/page_44_panel_02_final.jpg", MF) == ""
      and "2 heads" not in show_manifest("pages.44", manifest_path=MF), "")
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["44"]["panels"]["2"]["extra_figures"] = ""
data["pages"]["44"]["panels"]["2"]["cast"] = ["CHAR_01", "CHAR_02"]
data["pages"]["44"]["panels"]["2"]["face_boxes"] = ["30, 10, 52, 34"]
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
check("too few heads for the names is caught too - lettering would sit a bubble on nobody",
      "was recorded with 1 head" in promotion_gate("pages/page_44_panel_02_final.jpg", MF), "")

# ---- a page can be worked in its own conversation because the file says everything ----------------
from tools.page_brief import compose_brief, issue_status, page_brief, page_recap, page_status

man44 = json.load(open(MF, encoding="utf-8"))
check("one line says how far a page has really got, counting files rather than intentions",
      page_status(man44, 44) == "page 44: 2 panels, art 2/2, lettered 0/2, page not assembled",
      page_status(man44, 44))
check("a page in the manifest with nothing in it reads as not planned, not as empty",
      page_status({"pages": {"5": {}}}, 5) == "page 5: not planned")
book = issue_status(man44)
check("the whole book is one line per page, and the status line is not a guess",
      len(book.splitlines()) == 1 + len(man44["pages"])
      and all(ln.startswith("page ") for ln in book.splitlines()[1:]), book[:120])
interrupted = {**man44, "pages": {**man44["pages"], "44": {
    **man44["pages"]["44"], "panels": {**man44["pages"]["44"]["panels"], "1": {
        **man44["pages"]["44"]["panels"]["1"], "final_image": "", "panel_pdf": "gray_a.png"}}}}}
check("a panel whose only surviving evidence is its PDF counts as drawn, so a restarted run does not "
      "draw it again",
      page_status(interrupted, 44) == page_status(man44, 44), page_status(interrupted, 44))
check("and the recap says art, not no art, for that panel",
      "[Alora, art," in page_recap(interrupted, 44), page_recap(interrupted, 44)[:160])
from tools.page_brief import page_complete
done44 = {**man44, "pages": {**man44["pages"], "44": {**man44["pages"]["44"], "panels": {
    "1": {**man44["pages"]["44"]["panels"]["1"], "elements": [{"style": "speech"}]},
    "2": {**man44["pages"]["44"]["panels"]["2"], "elements": [], "lines": []}}}}}
os.makedirs("pages", exist_ok=True)
open("pages/page_44.pdf", "wb").write(b"%PDF-1.4\n")
check("a page is finished work only when its art, its lettering and its assembled PDF all exist",
      page_complete(done44, 44) and not page_complete(man44, 44), page_status(done44, 44))
unbound = {**done44, "pages": {"47": done44["pages"]["44"]}}
check("assembled means assembled: a page of perfect panels that was never laid out is still open",
      not page_complete(unbound, 47), "")
def _panels44(**over2):
    return {**done44, "pages": {"44": {**done44["pages"]["44"], "panels": {
        **done44["pages"]["44"]["panels"],
        "2": {**done44["pages"]["44"]["panels"]["2"], **over2}}}}}


check("a silent panel needs no bubbles to be finished, but words without bubbles are unfinished work",
      page_complete(done44, 44) and not page_complete(
          _panels44(elements=[], lines=[{"who": "Alora", "text": "Not this."}]), 44), "")
check("a page with a flag on it is never called finished, because the flag is the page saying otherwise",
      not page_complete(_panels44(qc_flags=["two heads for one name"]), 44)
      and not page_complete(_panels44(redraw=True), 44), "")
check("so a restarted run resumes: the driver skips pages the file says are done and works the rest",
      "page_complete(manifest, n)" in _src and "already drawn, lettered and assembled" in _src, "")
check("and a run that found nothing to do says so instead of silently recompiling",
      "if not worked:" in _src and "Name a page" in _src, "")

lettered = {**man44, "pages": {**man44["pages"], "44": {
    **man44["pages"]["44"], "panels": {**man44["pages"]["44"]["panels"],
                                       "1": {**man44["pages"]["44"]["panels"]["1"],
                                             "elements": [{"style": "speech"}]}}}}}
rec = page_recap(lettered, 44)
check("the recap reads down the page the way a reader did - who is in it, what it ends on, what is done",
      rec.index("  1: [Alora, art, lettered]") < rec.index("  2: [") and "Still here." in rec
      and "art, wordless" in rec, rec)
written = page_recap({**man44, "pages": {**man44["pages"], "44": {
    **man44["pages"]["44"], "recap": "The candle burned down to the third mark."}}}, 44)
check("a recap the director wrote replaces the derived one, because it knows things the fields do not",
      "candle burned down" in written and "Still here" not in written, written)
brief44 = compose_brief(man44, 44, 22)
check("a briefing is a few hundred characters, not a chapter of the issue",
      len(brief44) < 1600 and "PAGE 44 of 22" in brief44 and "Work this page only" in brief44,
      len(brief44))
crowd = {"pages": {str(p): {"page_goal": "g" * 300, "panels": {
    str(i): {"beat_type": "action_beat", "story_beat": "x" * 300, "cast": "CHAR_01", "final_image": "",
             "lines": [{"text": "word " * 60}], "elements": []} for i in range(1, 10)}}
    for p in (45, 46)}}
check("even a nine-panel page of the longest beats the manifest can hold fits in a briefing",
      len(compose_brief(crowd, 46, 22)) < 1600, len(compose_brief(crowd, 46, 22)))
check("and the tool says so when there is no manifest to brief from",
      "cannot read" in str(page_brief(1, manifest_path="nope_manifest.json")), "")

# ---- the driver runs one page per conversation ------------------------------------------------------
from tools.page_brief import page_order, parse_pages

check("the issue is driven one page per run, each briefed from the file rather than remembered",
      "for n in page_order(manifest, wanted):" in _src and "compose_brief(manifest, n)" in _src
      and "reset=False" not in _src, "")
check("how long the book is comes from the manifest, not from whoever started the run",
      "of 9" in compose_brief({"page_count": 9, "pages": {"3": {"panels": {"1": {}}}}}, 3), "")
check("no conversation is allowed to run the whole book: the step cap is a page's worth of steps",
      "max_steps=250" not in _src and "max_steps=40" in _src, "")
check("a page that will not finish stops the run instead of the issue, and says how to resume",
      "re-run this script with" in _src, "")
check("a page is finished when the files say so, not when the conversation stopped talking",
      "if page_complete(manifest, n):" in _src and "max_steps_error" in _src, "")
check("an unfinished page is named with what the files still miss, and worked once more",
      "page_status(manifest, n)" in _src and "for attempt in (1, 2):" in _src, "")

# ---- the framework contract ------------------------------------------------------------------------
# Dependencies float here on purpose: the pipeline is built against whatever smolagents does next, so a
# breaking move should cost seconds here rather than arrive as a run that quietly stopped finishing pages.
# (It has already paid for itself once: the token count the driver prints moved off `get_total_tokens()`
# onto `token_usage.total_tokens`, which surfaced as a page report with no cost on it and no error.)
# Every line below is a name the driver or every tool already leans on. None of them touches a model, a
# server or a file, which is why the suite can say in two minutes what a live run would take an hour to
# discover.
import dataclasses as _dc
import inspect as _insp
import smolagents as _sa
from tools.bubble_planner import place_panel_text as _plan_tool

_NAMES = ("ChatMessage", "MessageRole", "OpenAIServerModel", "ToolCallingAgent", "ToolCollection",
          "CodeAgent", "Tool", "tool")
check("the framework still hands over every name the run is built from",
      all(hasattr(_sa, n) for n in _NAMES), [n for n in _NAMES if not hasattr(_sa, n)])
check("a finished conversation still reports a state, and out of steps is still one of its values",
      _dc.is_dataclass(_sa.RunResult)
      and any(f.name == "state" and "max_steps_error" in str(f.type) for f in _dc.fields(_sa.RunResult)),
      [f.name for f in _dc.fields(_sa.RunResult)] if _dc.is_dataclass(_sa.RunResult) else _sa.RunResult)
check("a page is still run the way the driver runs it: under a step cap, with the full result asked for",
      {"max_steps", "return_full_result"} <= set(_insp.signature(_sa.MultiStepAgent.run).parameters),
      list(_insp.signature(_sa.MultiStepAgent.run).parameters))
check("a specialist still takes its tools, its model, and a step cap it inherits from the base agent",
      {"tools", "model"} <= set(_insp.signature(_sa.ToolCallingAgent.__init__).parameters)
      and "max_steps" in set(_insp.signature(_sa.MultiStepAgent.__init__).parameters),
      list(_insp.signature(_sa.ToolCallingAgent.__init__).parameters))
check("the guard on the local model can still build a message and read a role back off one",
      _dc.is_dataclass(_sa.ChatMessage)
      and {"role", "content"} <= {f.name for f in _dc.fields(_sa.ChatMessage)}
      and getattr(_sa.ChatMessage(role=_sa.MessageRole.USER,
                                  content=[{"type": "text", "text": "x"}]), "role", None)
      == _sa.MessageRole.USER, "")
check("what a page cost is still readable off the result, whatever the framework calls it this month",
      "token_usage" in {f.name for f in _dc.fields(_sa.RunResult)}
      and "total_tokens" in {f.name for f in _dc.fields(_sa.monitoring.TokenUsage)}
      and "run_tokens" in _src and "token_usage" in _src,
      [f.name for f in _dc.fields(_sa.RunResult)])
check("a documented python function still becomes a tool an agent can be handed",
      getattr(_plan_tool, "name", "") == "place_panel_text"
      and callable(getattr(_plan_tool, "forward", None)) and len(str(_plan_tool.description)) > 40
      and bool(_plan_tool.inputs), (type(_plan_tool).__name__, getattr(_plan_tool, "name", None)))
check("`12-20` is nineteen conversations and `12` is one, whatever spelling it arrives with",
      parse_pages("12-20") == list(range(12, 21)) and parse_pages("12 to 14") == [12, 13, 14]
      and parse_pages("12") == [12] and parse_pages("") == [], parse_pages("12-20"))
half = {"page_count": 6, "pages": {"1": {"panels": {"1": {}}}, "2": {"panels": {"1": {}}}}}
order = page_order(half)
check("a half-finished book is finished in page order, cover last",
      order == [1, 2, 3, 4, 5, 6, 0], order)
check("an argument says exactly which conversations to run, cover included if it names one",
      page_order(half, [0, 4, 5]) == [0, 4, 5], page_order(half, [0, 4, 5]))
check("a book with no page map at all is told that, rather than being nagged page by page",
      "this issue has no `page_map`" in compose_brief(half, 3, 6), compose_brief(half, 3, 6)[:200])
check("a page a page map skips over is said out loud in its brief, not planned blind",
      "has no line in `page_map`" in compose_brief({"page_map": {"1": "x", "2": "y"}, **half}, 3, 6), "")
check("and a page that has one is briefed with it, which is what saves the story from being re-read",
      "Quin reaches the cell before the barrier fails" in compose_brief(
          {"page_map": {"3": "Quin reaches the cell before the barrier fails"}, **half}, 3, 6), "")

# ---- the bubble planner ------------------------------------------------------------------------------
# These five checks are each one bug that cost a live run: the two hard rules silently cancelling
# themselves out, and boxes printed past the frame's edge. Both look like a clean panel from the planner
# and a broken panel on the page, which is the worst kind of failure to leave untested.
import tools.bubble_planner as bp

_prefix = bp._integral(bp._mask(fitz.Rect(0, 0, 10, 10)))
check("the vectorised box sum reads the whole box, not an empty offset",
      int(bp._grid(_prefix, 6, 6)[0, 0]) == 36, bp._grid(_prefix, 6, 6)[0, 0])
_one = bp.Field([fitz.Rect(30, 30, 50, 50)])
_one.add_heads()
_one.add_edges()
_two = bp.Field([fitz.Rect(10, 10, 20, 20)])
_two.add_heads()
_two.add_edges()
_two.add_occupied(fitz.Rect(40, 40, 62, 62), fitz.Rect(44, 44, 58, 58))
check("the field measures a box against a face the same way the page does",
      _one.face_overlap(fitz.Rect(34, 34, 54, 54)) > bp.FACE_ALLOW
      and _one.face_overlap(fitz.Rect(60, 60, 74, 70)) == 0.0, _one.face_overlap(fitz.Rect(34, 34, 54, 54)))
check("a second bubble cannot be written across the first one's words",
      not bool(_two.legal(fitz.Rect(48, 48, 60, 56))) and bool(_two.legal(fitz.Rect(70, 70, 84, 80))), "")
check("a bubble's own shape costs ground, so the next one is pushed off it",
      bool(_two.legal(fitz.Rect(70, 70, 84, 80)))
      and float(np.max(_two.build().soft[45:57, 45:57])) > 0.0, "")

_font = shapes.get_font(shapes.HOUSE_FONT)
_syn = {"face_boxes": [[20, 8, 34, 28]], "elements": [
    {"style": "speech", "text": "The gate is still warm. Somebody opened it from the inside.",
     "tail_tip_pct": [27.0, 24.0]}]}
_synres = bp.plan_panel(json.loads(json.dumps(_syn)), _font, "comic", 282.0, 222.0)
_tall = bp.plan_panel({"face_boxes": [[20, 8, 34, 28]], "elements": [
    {"style": "speech", "text": " ".join(["the archive repeats itself"] * 14),
     "tail_tip_pct": [27.0, 24.0]}]}, _font, "comic", 282.0, 222.0)
_spot = _synres["placements"][0]
_box = _spot["rect_pct"]
check("the planner places the copy rather than giving up on it", _spot.get("placed"), _spot.get("why"))
check("a planned box is named inside the frame it prints in",
      all(-0.05 <= v <= 100.0 for v in _box) and _box[2] > _box[0] and _box[3] > _box[1], _box)
check("every box the planner offers keeps the face clearer than the page's own limit allows",
      all(p.get("face_overlap", 0.0) <= bp.FACE_ALLOW for p in _synres["placements"] + _tall["placements"]),
      [p.get("face_overlap") for p in _synres["placements"] + _tall["placements"]])
check("copy with no room left in it is reported as needing to be split, not crammed",
      (not _tall["placements"][0].get("placed")) or max(_tall["placements"][0]["height_pct"],
                                                        _tall["placements"][0]["width_pct"]) <= 98.0,
      _tall["placements"][0])

print("\nFAILURES:", fails if fails else "none")
print("ALL PASS" if not fails else "HAD FAILURES")
