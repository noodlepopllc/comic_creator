# Can SenseNova letter a comic panel by itself?

Requirement ticket `9b2710ff20`. Everything measurable about a render lives in
[results/measurement.csv](results/measurement.csv) — one row per render, including the exact prompt
that produced it. Nothing here changes shipped code; the study drives `utils/sensenova.py` the way
the pipeline drives any worker.

## The question

Today a panel is drawn clean and lettered as vectors by `render_comic_page`: the manifest decides
where every balloon sits (`rect_pct`), where its tail points (`tail_tip_pct`), and what it says.
SenseNova draws text legibly, so if it can also draw balloons *where told*, whole panels could come
out finished and the lettering pass disappears. That is the trade being measured: one call instead
of draw-then-letter, against losing the coordinates that make a page editable.

## Arms

| Arm | Asks | Ticket |
| --- | --- | --- |
| A1 | text fidelity: exact words in a small panel, 3 seeds | 10297fdd84 |
| A2 | multi-balloon: three lines, two speakers, correct tails | 10297fdd84 |
| A3 | captions and SFX instead of dialogue (`--no-dialog`) | 10297fdd84 |
| A4t | placement: does it honour the authored `rect_pct` band (`--place directed`) | 1d653b01e8 |
| A4u | layout nobody directs: compose the page from the words alone (`--place none`) | 1d653b01e8 |
| A5f | lettering forms: speech, thought, narrator and SFX in one panel (`--forms`) | 10297fdd84 |
| A7 | character consistency through `-I` reference sheets | f88e1b46c2 |
| B  | Klein baseline, same prompts, for comparison | 4ba97bd451 |
| C  | hybrid: Klein art, SenseNova lettering pass, and 2560 px | 202c1d59de |

The authoritative mapping is [traceability.csv](traceability.csv) — requirement, threshold, arm,
ticket, evidence needed and the evaluator that decides — which `publish.py` turns into the
requirement's page. This table is the short version and drifts; that one is regenerated.

A4t and A4u are the same panels told two different ways. Directed placement turned out to work well
enough that hitting a named rectangle is not the interesting question, so it stayed as the control
and A4u carries the requirement.

## Lettering forms

The model is told which *form* each piece of lettering takes, in the words the vector renderer
already uses for it (`comic_shapes.READING_STYLES`, `render_comic_page` element styles): `speech`,
`thought`, `whisper`, `shout`, `caption`/`narrator`, `sfx`, `plain_text`. One phrasing per form, in
`probe.py:FORMS`, used by both prompt paths.

The shapes are not interchangeable, and the wording says so: a thought bubble is a scalloped cloud
with a trail of small clouds and **no** pointed tail, a narrator box is a square-cornered rectangle
with **no** tail, and only `speech` and `shout` get a tail that has to reach a mouth. Ask for a
thought bubble "pointing at the speaker's mouth" and you are asking for a speech balloon drawn
badly.

Two traps this closed. The study had only ever asked for speech balloons (and caption boxes in one
path), so thought bubbles and narrator boxes were simply untested. And in the prose path an
unrecognised kind fell through to "expressive sound-effect lettering" — a `thought` line would have
been drawn as an explosion. An unknown kind is now an error, not a balloon-shaped guess.

**Colour is part of the form.** Only the narrator box was ever described as yellow, which left the
other forms uncoloured and let the yellow drift: measured on the same panel, a thought cloud came
out `#f0f0a0` next to a `#f0f090` narrator box, and in that render the three forms were confused;
where the cloud stayed `#f0f0f0` white, all three read correctly. So every form now states its
fill, the `TEXT` slot says balloons and thought clouds are white and only a narrator box is yellow,
and two instruments keep it honest: `shape.container_color` reports the modal colour of the light
pixels in a lettering crop (shown per object as `BALLOON[white]`), and `score.form_colour` compares
each asked form in `asked_forms` against the fill of the object carrying its words.

Panels carrying more than one form at once are scripted in [forms.csv](forms.csv), not in code:
which page, which panel, which role, which form, which words.

## Instruments

Three, because each one alone has already been caught wrong:

- [shape.py](shape.py) — groups OCR lines into **lettering objects** (a balloon is an object, its
  wrapped lines are not), then classifies each: `BALLOON`, `PARTIAL FIELD`, `FLAT WHITE TYPE`.
  Geometry, not opinion: hull the white pixels and measure the share of that hull that is white.
  Calibrated on drawn ground truth (`python studies/sensenova/shape.py --selftest` → balloon 0.71,
  flat type 0.40). Both OCR and the vision model called flat display type "a speech bubble", so
  this is the only instrument that answers R4.
- [ocr.py](ocr.py) / the OCR half of [score.py](score.py) — what the pixels literally say, matched
  per authored string, allowing wrapped lines inside one object but never across two. Cap heights
  are reported in **print millimetres** at 220 PPI, since that is what legibility actually means.
- the vision half of [score.py](score.py) via `utils/vision_inspect.py` — the local qwen model
  reads beat, composition and tail direction. It reads intent, so it will happily "see" a phrase the
  render misspelled; the OCR line is what disagrees with it, and both get recorded.

## Running

```
python studies/sensenova/probe.py --page 3 --panel 2 --template slotted --prompt-only
python studies/sensenova/probe.py --page 3 --panel 2 --template slotted --seeds 42,43 --arm A1t \
       --emit-jobs files/tmp/sens_feas/jobs_A1t.jsonl
python studies/sensenova/batch.py files/tmp/sens_feas/jobs_A1t.jsonl     # one load, many renders
python studies/sensenova/score.py --arm A1t                              # measure + read every row
python studies/sensenova/score.py --arm A1t --no-read                    # re-measure only
```

`--page` is the manifest's page key (0 is the cover), `--panel` is 1-based inside it. Prompts are
built from the manifest — page goal, panel beat, style bible, cast, and the authored dialogue
quoted exactly — so re-running after a manifest edit tests the story, not a hardcoded string.

Renders go to `files/tmp/sens_feas/` (binary, not versioned). `measurement.csv` is versioned: it is
the study's record.

## Prompt shape

The `slotted` template is what is being tested, because the prose version was not comparable to
anything real:

```
STYLE: <style bible>
CHARACTER: <cast sheet text>
PANEL: (<beat_type>) <story_beat>
DIALOGUE: a white speech balloon with a thick black outline and a pointed tail, in the <region> of
          the panel, its box spanning roughly x A-B% and y C-D%, the tail pointing <direction> into
          the speaker's mouth, containing exactly the words "..."
TEXT: all caps, high contrast, no series title, no masthead, no other words
MOOD: <page_goal>
```

Region, band and tail direction come from the panel's own `rect_pct`, `tail_tip_pct` and
`face_boxes`. The series title is deliberately absent: naming it made the model draw a cover,
masthead included. Panels drawn from behind have face boxes annotated `back`, so a tail there can
only reach the back of a head — that is the page's staging, not the model's failure.

## Cost, measured

| What | Number |
| --- | --- |
| load, warm, in one process | 53 s |
| render 672x1120 (8 steps) | 27–35 s, 4.0 GB peak |
| render 1792x928 (8 steps) | 33 s, 4.0 GB peak |
| cold one-shot CLI, first run | 1014 s |

The one-shot CLI pays the whole model load per image, so as a delivery shape it costs ~15 min of
load per panel on top of the render. Amortised, SenseNova is ~30 s a panel on an RTX 5060 Ti.
