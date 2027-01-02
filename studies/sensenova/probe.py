"""SenseNova feasibility probe - ticket 1a78f86122 (child of requirement 9b2710ff20).

Renders real panels from a real issue through utils/sensenova.py and records one CSV row per
render: what was asked for, what it cost, and the fields later children fill in by hand. Nothing
here is shipped code; it drives the worker as a subprocess exactly as the MCP server does.

  python studies/sensenova/probe.py --selftest
  python studies/sensenova/probe.py --arm A1 --page 2 --panel 3 --seeds 42,43,44
  python studies/sensenova/probe.py --arm C4 --page 2 --panel 1 --seeds 42 --long-side 2560 --no-dialog

The prompt comes from the manifest so the test is real work: page goal, panel beat, style bible,
characters, and the authored dialogue quoted exactly. Baked text is the whole point, so the usual
"no text, no speech bubbles" suffix is replaced by explicit bubble instructions; everything else
matches how pages are made today.
"""

import argparse
import csv
import json
import os
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "files" / "tmp" / "sens_feas"
CSV_PATH = Path(__file__).resolve().parent / "results" / "measurement.csv"
SCRIPT = ROOT / "utils" / "sensenova.py"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"

PRINT_PPI = 220.0     # the number plan_comic_page buys pixels with
MAX_LONG = 2560       # documented ceiling for these models
SNAP = 16             # DiTs want dimensions on a multiple

COLUMNS = [
    "arm", "page", "panel", "dialog", "model", "steps", "seed", "width", "height", "seconds",
    "peak_vram_mb", "authored_text", "rendered_text", "accuracy", "cap_height_px",
    "cap_height_mm", "region_hit", "tail_on_head", "face_overlap", "crosses_border", "output",
    "prompt", "notes", "ocr_boxes", "editor_read", "lettering_form", "extra_text",
    "asked_forms", "form_colour", "print_in",
]
# Order matches results/measurement.csv's existing header, and the set is every column the
# scorer writes too. append_row trusts the file's header over this list, but a fresh CSV has to
# come out with all of it or the next appended row shifts again.


def as_list(v):
    """Manifest pages/panels are dicts keyed by number-ish strings: sort numerically, never
    lexicographically, or page 10 lands between page 1 and page 2."""
    if v is None:
        return []
    if isinstance(v, dict):
        try:
            return [v[k] for k in sorted(v, key=lambda x: (0, int(x)))]
        except ValueError:
            return [v[k] for k in sorted(v, key=str)]
    return v


def load_panel(issue, page, panel):
    """`page` is the manifest's own page key (0 = the cover), `panel` is 1-based within it."""
    man = json.loads((ROOT / issue / "comic_manifest.json").read_text(encoding="utf-8"))
    pg = as_list(man.get("pages"))[page]
    pan = as_list(pg.get("panels"))[panel - 1]
    raw = man.get("characters")
    if isinstance(raw, dict):
        chars = dict(raw)
    else:
        chars = {c.get("id", "CHAR_%02d" % i): c for i, c in enumerate(as_list(raw), 1)}
    # Panels cast characters by name; sheets may be keyed by id. Index both, or the CHARACTER slot
    # comes out empty and the model invents a stranger.
    for v in list(chars.values()):
        if isinstance(v, dict):
            for alias in (v.get("name"), v.get("id")):
                if alias:
                    chars.setdefault(str(alias), v)
    return man, pg, pan, chars


def panel_px(pan, long_side=None):
    """Panel pixels the way the pipeline actually works.

    The planner's `recommended_px` is what pages are really rendered at, and it is far larger than
    print density (this book's 412x679 print rect is worked at 672x1104). Rendering at print size
    was my error, not the model's: lettering has 2.7x fewer pixels to be legible in.
    """
    rec = pan.get("recommended_px")
    if rec:
        w, h = int(rec[0]), int(rec[1])
    else:
        rect = pan["pdf_rect"]
        w = round((rect[2] - rect[0]) / 72.0 * PRINT_PPI)
        h = round((rect[3] - rect[1]) / 72.0 * PRINT_PPI)
    if long_side and long_side != max(w, h):
        k = long_side / float(max(w, h))
        w, h = int(round(w * k)), int(round(h * k))
    if max(w, h) > MAX_LONG:
        k = MAX_LONG / float(max(w, h))
        w, h = int(round(w * k)), int(round(h * k))
    return max(SNAP, (w // SNAP) * SNAP), max(SNAP, (h // SNAP) * SNAP)


def authored_texts(pan):
    out = []
    for e in as_list(pan.get("elements")):
        t = (e.get("text") or "").strip()
        if t:
            out.append((e.get("type") or e.get("style") or "text", t))
    if not out:
        for ln in as_list(pan.get("lines")):
            t = (ln.get("text") or "").strip()
            if t:
                out.append((ln.get("kind", "speech"), t))
    return out


def region_name(rect, cx=None, cy=None):
    """Name a 3x3 region from a rect_pct, for prompts that place lettering in words.

    y is measured from the top, which is what render_comic_page's fitz rects use: this panel's
    authored whisper balloon is rect [1,1,33,22] with its tail tip at [45,10] and the face box at
    39,12,51,26, i.e. a balloon in the top-left whose tail drops into the mouth.
    """
    x = cx if cx is not None else (rect[0] + rect[2]) / 2.0
    y = cy if cy is not None else (rect[1] + rect[3]) / 2.0
    vx = "left" if x < 37 else ("center" if x < 63 else "right")
    vy = "top" if y < 33 else ("middle" if y < 66 else "bottom")
    return vy if vx == "center" else vy + "-" + vx


def tail_word(tail_tip, face):
    """How a balloon tail has to travel, from the authored tail tip to the authored face centre."""
    if not tail_tip or not face:
        return "pointing at the speaker's mouth"
    dx = face[0] - tail_tip[0]
    dy = face[1] - tail_tip[1]
    v = "down" if dy > 4 else ("up" if dy < -4 else "")
    h = "right" if dx > 4 else ("left" if dx < -4 else "")
    if v and h:
        return "pointing %s-%s into the speaker's mouth" % (v, h)
    return "pointing %s into the speaker's mouth" % (v or h or "inward")


def face_center(pan):
    import re

    for fb in as_list(pan.get("face_boxes")):
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", fb if isinstance(fb, str) else ",".join(map(str, fb)))]
        if len(nums) >= 4:
            return ((nums[0] + nums[2]) / 2.0, (nums[1] + nums[3]) / 2.0)
    return None


def face_boxes(pan):
    import re

    out = []
    for fb in as_list(pan.get("face_boxes")):
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", fb if isinstance(fb, str) else ",".join(map(str, fb)))]
        if len(nums) >= 4:
            out.append(((nums[0] + nums[2]) / 2.0, (nums[1] + nums[3]) / 2.0))
    return out


def face_for(e, pan):
    """The face this balloon belongs to: the one nearest its authored tail tip.

    Always using face_boxes[0] aimed the second balloon of a two-shot at the wrong character,
    which is what the render faithfully drew. Panels shot from behind have face boxes annotated
    "back", so a tail there can only reach the back of a head - that is the page's design, not the
    model's failure, and it should be recorded as such.
    """
    boxes = face_boxes(pan)
    if not boxes:
        return None
    tip = e.get("tail")
    if not tip:
        return boxes[0]
    return min(boxes, key=lambda c: (c[0] - tip[0]) ** 2 + (c[1] - tip[1]) ** 2)


def where(rect):
    """Words plus the authored band, because a 3x3 grid put two different balloons in 'top-left'."""
    if not rect:
        return "in the panel"
    return ("in the %s of the panel, its box spanning roughly x %d-%d%% and y %d-%d%%"
            % (region_name(rect), rect[0], rect[2], rect[1], rect[3]))


def element_plan(pan):
    """Authored lettering with its real coordinates, so placement is asked for in data, not prose."""
    out = []
    for e in as_list(pan.get("elements")):
        if not (e.get("text") or "").strip():
            continue
        out.append({"style": e.get("style") or "speech", "text": " ".join(e["text"].split()),
                    "rect": e.get("rect_pct"), "center": e.get("center_pct"),
                    "tail": e.get("tail_tip_pct"), "speaker": e.get("speaker")})
    return out


FORMS = {
    # One sentence per lettering form, in the pipeline's own vocabulary (comic_shapes.READING_STYLES
    # and render_comic_page's element styles). What each form *is* lives here, once: a thought cloud
    # has puffs and no tail, a narrator box is a rectangle with no tail, only speech and shouts have
    # a tail that has to reach a mouth. Placement words are added on top by cue().
    "speech": 'a white speech balloon with a thick black outline and a single pointed tail into the '
              'speaker\'s mouth, containing exactly the words "%s"',
    "thought": 'a thought bubble drawn as a soft scalloped cloud in plain white with a trail of '
               'three small clouds rising from it toward the thinker\'s head, no pointed tail, and '
               'no yellow or coloured fill, containing exactly the words "%s"',
    "whisper": 'a whisper balloon with a dashed broken outline, plain white fill and no tail, '
               'containing exactly the words "%s"',
    "shout": 'a shout balloon drawn as a jagged starburst in plain white with a pointed tail into '
             'the speaker\'s mouth, containing exactly the words "%s"',
    "caption": 'a rectangular narrator box with square corners, pale yellow fill and a black '
               'outline, no tail, containing exactly the words "%s"',
    "sfx": 'the sound effect "%s" as expressive sound-effect lettering that is part of the artwork '
           'itself',
    "plain_text": 'the words "%s" as plain lettering with no container',
}
ALIASES = {"bubble": "speech", "balloon": "speech", "cap": "caption", "narrator": "caption",
           "text": "plain_text", "sound": "sfx", "sound_effect": "sfx"}
TAILED = ("speech", "shout")          # only these forms can point at a mouth
STUDY = Path(__file__).resolve().parent


def owner_for(speaker, man):
    """How to describe the person who owns this balloon, without ever naming them.

    "The speaker's mouth" is not a description: with two figures in the frame the model has to invent
    a speaker, and it picks by geometry - the tail lands on whoever is nearest. A proper name works
    better but leaks into the art as baked text, so the manifest carries a short visual descriptor per
    character (`prompt_descriptor`) and that is what the tail is bound to. No descriptor, no claim:
    the phrasing falls back to the old wording rather than guessing.
    """
    if not speaker:
        return ""
    chars = (man or {}).get("characters") or {}
    found = chars.get(str(speaker)) if isinstance(chars, dict) else next(
        (c for c in chars if isinstance(c, dict) and str(c.get("id") or c.get("name")) == str(speaker)), None)
    if not isinstance(found, dict):
        return ""
    return str(found.get("prompt_descriptor") or "").strip()


def cue(kind, text, where_txt="", tail_txt="", who=""):
    """One lettering form, phrased once, optionally with a place, a tail direction and an owner.

    A kind outside the vocabulary used to fall through to "sound-effect lettering", which silently
    turned a thought bubble into an explosion. Here that is an error instead.
    """
    k = ALIASES.get(kind, kind)
    if k not in FORMS:
        raise SystemExit("probe.py: lettering kind %r is not a form the pipeline draws. "
                         "Known: %s" % (kind, ", ".join(sorted(set(list(FORMS) + list(ALIASES))))))
    body = FORMS[k] % text
    if k not in TAILED:
        tail_txt = ""            # a thought cloud that "points at the mouth" is not a thought cloud
    if who:
        body = body.replace("the speaker's mouth", "the mouth of the " + who)
        tail_txt = tail_txt.replace("the speaker's mouth", "the mouth of the " + who)
    extra = " ".join(x for x in (where_txt, tail_txt) if x)
    return body + (", " + extra if extra else "")


def load_forms(path=None):
    """The forms arm's script: which panel says what, in which lettering form. Data, so the case
    list can be edited without touching the prompt code."""
    p = Path(path) if path else STUDY / "forms.csv"
    out = {}
    if not p.is_file():
        return out
    with p.open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            out.setdefault((str(r["page"]), str(r["panel"])), []).append(
                {"style": r["kind"].strip(), "text": r["text"].strip()})
    return out


def build_prompt(man, pg, pan, chars, dialog=True, signage_only=False, template="prose",
                 place="directed", forms=None, panel_key=None):
    if template == "slotted":
        """The labelled-slot shape: STYLE / CHARACTER / PANEL / DIALOGUE / TEXT / MOOD. Naming the
        slots keeps placement away from the description, and the placement comes from the panel's
        own authored coordinates instead of adjectives. The series title is left out on purpose:
        naming it made the model draw a cover, masthead included.
        """
        who = pan.get("characters") or pan.get("cast")
        cast = []
        for cid in ([who] if isinstance(who, str) else as_list(who)):
            c = chars.get(cid) or {}
            cast.append(("%s: %s" % (cid, str(c.get("appearance") or c.get("description") or ""))[:220]).strip())
        cues = []
        key = tuple(str(x) for x in (panel_key or ()))
        script = (forms or {}).get(key) or (element_plan(pan) if dialog else [])
        for e in script:
            t = e["text"].upper().strip('"').strip()
            if place == "none":
                # Arm A4u: the model composes the page. What we measured with directed placement is
                # that it already lays lettering out competently, so this arm asks only for the
                # words and judges the composition it chooses. No rects, no bands, no tail verbs.
                cues.append(cue(e["style"], t))
            elif not e.get("rect"):          # a forms script has no authored coordinates
                cues.append(cue(e["style"], t))
            elif e["style"] == "sfx":
                cues.append(cue("sfx", t, where(e["rect"])))
            else:
                cues.append(cue(e["style"], t, where(e["rect"]),
                                tail_word(e.get("tail"), face_for(e, pan)),
                                who=owner_for(e.get("speaker"), man)))
        lines = ["STYLE: " + str(man.get("style_bible") or "").strip()[:400],
                 "CHARACTER: " + "; ".join(c for c in cast if c),
                 "PANEL: (%s) %s" % (pan.get("beat_type", ""), str(pan.get("story_beat") or "").strip()),
                 "DIALOGUE: " + ("; ".join(cues) if cues else "no spoken lines in this panel"),
                 "TEXT: render all lettering in clean comic lettering, all caps, hand-lettered look, high "
                 "contrast against what is behind it. Balloons and thought clouds are white; only a "
                 "narrator box is yellow. Do not write the series title, no masthead, no logo, "
                 "no page number, no credits, and no other words than those listed above.",
                 "MOOD: " + str(pg.get("page_goal", "")).strip()[:220],
                 "full bleed edge to edge artwork, no white border, no comic frame, no watermark"]
        return "\n".join(l for l in lines if l.strip())

    parts = [("Comic book panel, " + str(man.get("title", ""))).strip(),
             str(man.get("style_bible") or "").strip()[:400],
             ("Page goal: " + str(pg.get("page_goal", ""))).strip(),
             ("Panel beat (%s): %s" % (pan.get("beat_type", ""), pan.get("story_beat", ""))).strip()]
    who = pan.get("characters")
    for cid in ([who] if isinstance(who, str) else as_list(who)):
        c = chars.get(cid) or {}
        parts.append(("%s: %s" % (cid, str(c.get("appearance") or c.get("description") or ""))[:220]).strip())

    script = (forms or {}).get(tuple(str(x) for x in (panel_key or ())))
    texts = [(e["style"], e["text"]) for e in script] if script else (authored_texts(pan) if dialog else [])
    if texts:
        cues = [cue(kind, " ".join(t.split())) for kind, t in texts]
        parts.append("Letter the panel with " + "; ".join(cues) + ". Spell every word exactly as written, correct spelling, no extra or missing letters, and no other text anywhere in the image.")
    elif signage_only:
        parts.append("Include only in-world signage and one expressive sound effect; no speech bubbles, no dialogue text, no caption boxes.")
    else:
        parts.append("No lettering and no text of any kind in the image.")

    parts.append("full bleed edge to edge artwork, no white border, no comic frame, no watermark")
    return " ".join(p for p in parts if p)


class VRam(threading.Thread):
    """Peak memory.used seen on the GPU while rendering. Other processes on the box count too."""

    def __init__(self):
        super().__init__(daemon=True)
        self.stop = False
        self.peak = 0

    def run(self):
        while not self.stop:
            try:
                out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                     capture_output=True, text=True, timeout=5).stdout
            except Exception:
                return
            for line in out.splitlines():
                if line.strip().isdigit():
                    self.peak = max(self.peak, int(line.strip()))
            time.sleep(0.4)


def render(prompt, out_base, w, h, seed, refs=None):
    cmd = [str(PYTHON), str(SCRIPT), "-P", prompt, "-O", out_base, "-W", str(w), "-H", str(h), "-E", str(seed)]
    for r in refs or []:
        cmd += ["-I", r]
    # diffsynth prints load tips containing characters cp1252 cannot encode; without this the
    # child dies in a print() on the way to loading the model.
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    sampler = VRam()
    sampler.start()
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, env=env)
    dt = time.time() - t0
    sampler.stop = True
    sampler.join(timeout=2)
    if proc.returncode != 0:
        raise RuntimeError("sensenova.py exit %d: %s" % (proc.returncode, (proc.stderr or proc.stdout or "")[-1200:]))
    return dt, sampler.peak


def append_row(row):
    """Append one measurement. The file's own header decides the column order.

    COLUMNS is only the schema for a file that does not exist yet. Once it does, writing in
    COLUMNS order instead of header order is how a row silently shifts: score.py owns four
    columns of its own (ocr_boxes, editor_read, lettering_form, extra_text), so COLUMNS drifted
    behind the header by four and every field after the divergence landed one column to the
    left - authored text in the OCR column, forms in the accuracy column, and an empty output
    path the scorer then reported as a missing render.
    """
    WORK.mkdir(parents=True, exist_ok=True)
    have_header = CSV_PATH.is_file() and CSV_PATH.stat().st_size > 0
    fields = COLUMNS
    if have_header:
        with CSV_PATH.open(newline="", encoding="utf-8") as fh:
            fields = next(csv.reader(fh), None) or COLUMNS
        missing = [k for k in row if k not in fields]
        if missing:
            raise KeyError("measurement.csv has no column(s) %s - add them here and to the scorer "
                           "instead of dropping the evidence" % ", ".join(missing))
    with CSV_PATH.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        if not have_header:
            w.writeheader()
        w.writerow(dict((k, row.get(k, "")) for k in fields))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", default="Sand_Of_Broken_Skies")
    ap.add_argument("--arm", default="SELFTEST")
    ap.add_argument("--page", type=int, default=2)
    ap.add_argument("--panel", type=int, default=3)
    ap.add_argument("--seeds", default="42")
    ap.add_argument("--steps", type=int, default=8, choices=[4, 8])
    ap.add_argument("--long-side", type=int, default=None)
    ap.add_argument("--no-dialog", action="store_true", help="arm C: signage and SFX only")
    ap.add_argument("--refs", default="", help="comma separated references, uses the edit path")
    ap.add_argument("--place", choices=["directed", "none"], default="directed",
                    help="directed: name the region, band and tail from the manifest. "
                         "none: just the words and let the model compose the page (arm A4u)")
    ap.add_argument("--template", choices=["prose", "slotted"], default="prose",
                    help="prose blob, or the labelled STYLE/CHARACTER/PANEL/DIALOGUE/TEXT/MOOD slots")
    ap.add_argument("--forms", default=None, metavar="PATH",
                    help="lettering-form script (default studies/sensenova/forms.csv): panels listed "
                         "there are rendered saying those lines in those forms - speech, thought, "
                         "narrator, sfx - instead of the issue's own dialogue")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--prompt-only", action="store_true")
    ap.add_argument("--emit-jobs", metavar="PATH", default=None,
                    help="write the job list as JSONL for sens_batch.py instead of rendering")
    a = ap.parse_args()

    man, pg, pan, chars = load_panel(a.issue, a.page, a.panel)
    w, h = panel_px(pan, a.long_side)
    forms = {} if a.forms == "none" else load_forms(a.forms)
    script = forms.get((str(a.page), str(a.panel)))
    prompt = build_prompt(man, pg, pan, chars, dialog=not a.no_dialog, signage_only=a.no_dialog,
                          template=a.template, place=a.place, forms=forms,
                          panel_key=(a.page, a.panel))
    texts = [(e["style"], e["text"]) for e in script] if script else authored_texts(pan)
    authored = " | ".join(" ".join(t.split()) for _, t in texts) if not a.no_dialog else ""

    if a.prompt_only:
        print("panel px %dx%d\n\n%s" % (w, h, prompt))
        return

    seeds = [42] if a.selftest else [int(s) for s in a.seeds.split(",")]
    refs = [r.strip() for r in a.refs.split(",") if r.strip()]
    arm = "SELFTEST" if a.selftest else a.arm

    if a.emit_jobs:
        with open(a.emit_jobs, "a", encoding="utf-8") as fh:
            for seed in seeds:
                fh.write(json.dumps({"arm": arm, "page": a.page, "panel": a.panel, "seed": seed,
                                     "width": w, "height": h, "steps": a.steps, "refs": refs,
                                     "print_in": ",".join(str(x) for x in (pan.get("print_in") or [])),
                                     "output": str(WORK / ("%s_p%02d_panel_%02d_s%d.png" % (arm, a.page, a.panel, seed))),
                                     "prompt": prompt, "authored_text": authored,
                                     "asked_forms": " | ".join(k for k, _ in texts),
                                     "dialog": "signage-only" if a.no_dialog else "baked"},
                                    ensure_ascii=False) + "\n")
        print("jobs -> %s (%d)" % (a.emit_jobs, len(seeds)))
        return

    for seed in seeds:
        out_base = str(WORK / ("%s_p%02d_panel_%02d_s%d" % (arm, a.page, a.panel, seed)))
        try:
            secs, peak = render(prompt, out_base, w, h, seed, refs)
        except RuntimeError as exc:
            append_row({"arm": arm, "page": a.page, "panel": a.panel, "seed": seed, "width": w, "height": h,
                        "print_in": ",".join(str(x) for x in (pan.get("print_in") or [])),
                        "model": "sensenova", "steps": a.steps, "seconds": 0, "authored_text": authored,
                        "asked_forms": " | ".join(k for k, _ in texts),
                        "notes": "FAILED: " + str(exc)[:400]})
            print("FAIL %s s%d: %s" % (arm, seed, exc))
            continue
        append_row({"arm": arm, "page": a.page, "panel": a.panel,
                    "dialog": "signage-only" if a.no_dialog else "baked",
                    "model": "sensenova-edit" if refs else "sensenova", "steps": a.steps, "seed": seed,
                    "width": w, "height": h, "print_in": ",".join(str(x) for x in (pan.get("print_in") or [])),
                    "seconds": round(secs, 1), "peak_vram_mb": peak,
                    "authored_text": authored, "asked_forms": " | ".join(k for k, _ in texts),
                    "output": out_base + ".png", "prompt": prompt,
                    "notes": "measured fields still to fill"})
        print("ok %s p%02ds%d %dx%d %.1fs peak %d MB -> %s.png" % (arm, a.page, seed, w, h, secs, peak, out_base))

    print("csv: %s" % CSV_PATH)


if __name__ == "__main__":
    main()
