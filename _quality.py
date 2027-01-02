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
from tools.render_comic_page import render_comic_page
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

# ---- artwork keeps its proportions: the frame is a window, never a stretcher -------------
from PIL import Image

# The fixture this section works on: a two-panel page, drawn the way the pipeline draws it.
m = {"title": "q", "pages": {"1": {
    "page_goal": "g", "grid_matrix": [[1, 1], [2, 2]], "page_elements": [],
    "panels": {
        "1": {"beat_type": "establishing", "story_beat": "x", "dialogue_load": "none",
              "pdf_rect": [24.0, 24.0, 453.0, 365.0], "border": True, "final_image": "gray_a.png",
              "lines": [], "cast": [], "qc_flags": [], "baked_text": "clean", "face_boxes": []},
        "2": {"beat_type": "climax_splash", "story_beat": "x", "dialogue_load": "none",
              "pdf_rect": [24.0, 381.0, 453.0, 714.0], "border": True, "final_image": "gray_b.png",
              "lines": [], "cast": [], "qc_flags": [], "baked_text": "clean", "face_boxes": []},
    }}}}
json.dump(m, open(MF, "w", encoding="utf-8"), indent=2)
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

# ---- cast: who is on screen travels with the panel -------------------------
from tools.manifest_edit import edit_manifest, promotion_gate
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
check("and the plan tells the illustrator to fall back to it when a take has no room",
      "fallback_px" in said and "frame_win_pct" in said, said[-260:])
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
                      "import importlib.util,os,sys\nspec=importlib.util.spec_from_file_location('s',"
                      "os.environ['SRV'])\nm=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)"
                      "\nprint(int(m.IMAGE_SCRIPT.is_file()))",
                      ],
                     env={**os.environ, "SRV": str(srv), "COMIC_PROJECT_DIR": str(ROOT)},
                     capture_output=True, text=True, cwd=str(BOX)).stdout.strip() == "1",
      srv.name)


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

gate_page = {"beat_type": "reaction", "story_beat": "x", "dialogue_load": "light",
             "pdf_rect": [24.0, 24.0, 232.0, 292.0], "border": True, "final_image": "gray_a.png",
             "cast": [], "face_boxes": [], "qc_flags": [], "lines": [], "baked_text": ""}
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

# ---- set dressing is not lettering, and the refusal has to be actionable in one line --------------
data = json.load(open(MF, encoding="utf-8"))
data["pages"]["23"] = {"page_goal": "g", "grid_matrix": [[1]], "page_elements": [], "panels": {"1": {
    "beat_type": "dialogue_closeup", "story_beat": "x", "dialogue_load": "heavy",
    "pdf_rect": [24.0, 24.0, 159.0, 246.0], "border": True, "lines": [],
    "face_boxes": [], "qc_flags": [], "baked_text": ""}}}
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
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
      len(_toollists) == 3 and all("manifest_tools" in t for t in _toollists), _toollists)
check("and every role the skills tell to write something down is given the pen",
      all("discovery_tools" in t for t in _toollists), _toollists)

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
disc.record("director", "A page preview shows the gutter and the frame edges: read the page, not the panel",
            tags="page, preview, assembly")
check("a page preview and a story file are two different conversations",
      "read the page, not the panel" in disc.lessons_for_path("pages/page_01_preview.png")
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
disc.record("illustrator", "A second speaker in a two-hander sits below the opener so the order reads",
            tags="bubble, two_hander, closeup")
out43 = _render_panel(43, 1, manifest_path=MF)
check("a panel being rendered arrives with what drawing already knows about panels like it",
      "below the opener" in out43 and "Rendered" in out43, out43[-400:])

# ---- a drawing that grew a second person cannot be called finished --------------------------------
data = json.load(open(MF, encoding="utf-8"))
data["characters"] = {"CHAR_01": {"name": "Alora"}, "CHAR_02": {"name": "Quin"}}
data["pages"]["44"] = {"page_goal": "g", "grid_matrix": [[1, 2]], "page_elements": [], "panels": {
    "1": {"beat_type": "dialogue_closeup", "story_beat": "Alora alone", "dialogue_load": "single",
          "pdf_rect": [24.0, 24.0, 232.0, 189.0], "final_image": "gray_a.png", "frame_px": [429, 341],
          "recommended_px": [429, 341], "cast": ["CHAR_01"], "qc_flags": [],
          "baked_text": "one speech balloon, top right",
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
      promotion_gate("pages/page_44_panel_01_final.jpg", MF) == "",
      promotion_gate("pages/page_44_panel_01_final.jpg", MF)[:300])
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
check("too few heads for the names is caught too - someone on the panel has no face in the drawing",
      "was recorded with 1 head" in promotion_gate("pages/page_44_panel_02_final.jpg", MF), "")

data = json.load(open(MF, encoding="utf-8"))
data["pages"]["44"]["panels"]["1"]["baked_text"] = "clean"
json.dump(data, open(MF, "w", encoding="utf-8"), indent=2)
gate44b = promotion_gate("pages/page_44_panel_01_final.jpg", MF)
check("a panel that was given dialogue and came back with no lettering is not promotable",
      gate44b.startswith("BLOCKED") and "Still here." in gate44b and "recommended_px" in gate44b,
      gate44b[:200])

# ---- a page can be worked in its own conversation because the file says everything ----------------
from tools.page_brief import compose_brief, issue_status, page_brief, page_recap, page_status

man44 = json.load(open(MF, encoding="utf-8"))
check("one line says how far a page has really got, counting files rather than intentions",
      page_status(man44, 44) == "page 44: 2 panels, art 2/2, page not assembled",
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
check("a page is finished work when its art is on disk and its panels are laid out on a PDF",
      page_complete(done44, 44) and page_complete(man44, 44), page_status(done44, 44))
unbound = {**done44, "pages": {"47": done44["pages"]["44"]}}
check("assembled means assembled: a page of perfect panels that was never laid out is still open",
      not page_complete(unbound, 47), "")
def _panels44(**over2):
    return {**done44, "pages": {"44": {**done44["pages"]["44"], "panels": {
        **done44["pages"]["44"]["panels"],
        "2": {**done44["pages"]["44"]["panels"]["2"], **over2}}}}}


check("a panel's words are drawn into its art, so finished art is a finished panel, words or none",
      page_complete(done44, 44) and page_complete(
          _panels44(elements=[], lines=[{"who": "Alora", "text": "Not this."}]), 44), "")
check("a flag left on promoted art is a debt the book ships with, not a page that never finishes",
      page_complete(_panels44(qc_flags=["two heads for one name"]), 44)
      and "DEBTS" in page_status(_panels44(qc_flags=["two heads for one name"]), 44),
      page_status(_panels44(qc_flags=["two heads for one name"]), 44))
check("a redraw is unfinished work, whatever the art on the panel looks like",
      not page_complete(_panels44(redraw=True), 44), "")
check("and a flag on art that never landed is still unfinished work",
      not page_complete(_panels44(qc_flags=["two heads"], final_image="", panel_pdf=""), 44), "")
check("so a restarted run resumes: the driver skips pages the file says are done and works the rest",
      "page_complete(manifest, n)" in _src and "already drawn and assembled" in _src, "")
check("and a run that found nothing to do says so instead of silently recompiling",
      "if not worked:" in _src and "Name a page" in _src, "")

lettered = {**man44, "pages": {**man44["pages"], "44": {
    **man44["pages"]["44"], "panels": {**man44["pages"]["44"]["panels"],
                                       "1": {**man44["pages"]["44"]["panels"]["1"],
                                             "elements": [{"style": "speech"}]}}}}}
rec = page_recap(lettered, 44)
check("the recap reads down the page the way a reader did - who is in it, what it ends on, what is done",
      rec.index("  1: [Alora, art, words]") < rec.index("  2: [") and "Still here." in rec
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
from tools.plan_comic_page import plan_comic_page as _plan_tool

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
      getattr(_plan_tool, "name", "") == "plan_comic_page"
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

# ---- the post-process: one panel, fixed in a copy, so the drawn issue survives the attempt ----
from tools.fix_issue import copy_issue, fix_brief, fix_folder, pristine

fx = BOX / "fix_source"
(fx / "pages").mkdir(parents=True, exist_ok=True)
(fx / "comic_manifest.json").write_text(
    json.dumps({"title": "fx", "page_count": 1, "pages": {"1": {"panels": {"4": {}}}}}), encoding="utf-8")
(fx / "pages" / "page_01_panel_04_final.png").write_bytes(b"x")
(fx / "comic_manifest.json.lock").write_text("", encoding="utf-8")
attempt1 = fix_folder(fx)
copy_issue(fx, attempt1)
check("a fix run names its attempt beside the issue it came from", attempt1.name == "fix_source_fix1",
      attempt1.name)
check("the copy holds the art and leaves the stale lock behind",
      (attempt1 / "pages" / "page_01_panel_04_final.png").is_file()
      and not (attempt1 / "comic_manifest.json.lock").exists(), sorted(p.name for p in attempt1.iterdir()))
check("and the source keeps its own manifest",
      json.load(open(fx / "comic_manifest.json", encoding="utf-8"))["title"] == "fx", "")
(attempt1 / "comic_manifest.json").write_text('{"title": "ruined by attempt 1"}', encoding="utf-8")
check("a second attempt starts from the issue, not from what the first attempt did to it",
      pristine(attempt1).resolve() == fx.resolve()
      and fix_folder(pristine(attempt1)).name == "fix_source_fix2", pristine(attempt1).name)
torn = BOX / "torn_source"
torn.mkdir(exist_ok=True)
(torn / "comic_manifest.json").write_text('{"title": "whole", "page_count": 2}{"title": "frag',
                                          encoding="utf-8")
t1 = copy_issue(torn, BOX / "torn_source_fix1")
check("an issue caught mid-save is repaired in the copy, where repairing is free",
      json.load(open(t1 / "comic_manifest.json", encoding="utf-8"))
      == {"title": "whole", "page_count": 2}, "")
check("and the original keeps the bytes it was given",
      (torn / "comic_manifest.json").read_text(encoding="utf-8").startswith('{"title": "whole",'), "")
refused = ""
try:
    copy_issue(BOX / "not_an_issue", BOX / "never_made")
except FileNotFoundError as exc:
    refused = str(exc)
check("a folder with no manifest is refused, not copied", "no comic_manifest.json" in refused, refused)
twice = ""
try:
    copy_issue(fx, attempt1)
except FileExistsError as exc:
    twice = str(exc)
check("and a fix folder is never worked in twice", "never worked in twice" in twice, twice)
brief = fix_brief(1, 4, "she has two right arms", fx, attempt1)
check("the fix brief names the panel, the copy, the original, and the human's own words",
      all(s in brief for s in ("pages.1.panels.4", "fix_source_fix1", "fix_source",
                               "she has two right arms", "render_comic_panel(1, 4)", "qc_flags")),
      brief[:160])
check("and it says the drawing, not the flag, closes the debt", "closed by the drawing" in brief, "")
check("a redraw is told to carry the page's look, so fixing an arm cannot change an outfit",
      all(s in brief for s in ("previous approved panel", "palette", "prompt_traits", "style_bible")),
      "")
check("and drifting the page's look keeps the flag open instead of reading as cosmetic",
      "not cosmetic" in brief, "")
cover_brief = fix_brief(0, 1, "the badge overlaps the masthead", fx, attempt1)
check("a cover note is told the type is page furniture, so it edits and re-renders instead of redrawing",
      "pages.0.page_elements" in cover_brief and "page furniture" in cover_brief, cover_brief[:200])
check("and only a plain panel gets that furniture lecture", "page furniture" not in brief, "")
check("the merge on a cover fix is told to put the cover first", "the cover first" in brief, "")
os.environ["COMIC_ISSUE_DIR"] = str(attempt1)
(attempt1 / "comic_manifest.json").write_text(json.dumps({"page_count": 1}), encoding="utf-8")
outside = edit_manifest("page_count", "9", manifest_path=str(fx / "comic_manifest.json"))
check("a fix run cannot reach out of its own folder by path",
      "outside the folder this run owns" in outside
      and json.load(open(fx / "comic_manifest.json", encoding="utf-8"))["page_count"] == 1, outside[:120])
check("inside its own folder it still edits normally",
      "page_count: 1 -> 2" in edit_manifest("page_count", "2",
                                            manifest_path=str(attempt1 / "comic_manifest.json")), "")
del os.environ["COMIC_ISSUE_DIR"]
check("and with no run root set nothing is refused, so a normal run is untouched",
      "page_count" in edit_manifest("page_count", "1", manifest_path=str(fx / "comic_manifest.json")), "")
_orch = (ROOT / "comic_orchestrator.py").read_text(encoding="utf-8")
check("the fix rides the same command as the page loop, one flag set for one panel",
      "--page" in _orch and "--panel" in _orch and "--note" in _orch and "fix_brief" in _orch
      and "copy_issue" in _orch, "")
check("a fix run stops before the page loop, so it never plans a book it was asked to repair",
      _orch.rindex("if FIXING:") < _orch.index("for n in page_order("), "")

