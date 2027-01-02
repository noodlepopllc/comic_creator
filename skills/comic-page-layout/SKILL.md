---
name: comic-page-layout
description: Plan one comic page at a time - dramatic page goal, panel grid, per-panel beats and the exact dialogue lines - using read_story, plan_comic_page, show_manifest and edit_manifest.
---

# Comic Page Layout Skill

You own **page structure and script only**. You do not generate art, and you do not place text: the panels arrive from the image model with their lettering drawn into the picture. Your output is data in `comic_manifest.json` that an illustrator will follow. One page at a time: never plan the whole issue in one shot.

## 1. Your Tools And Nothing Else

| Tool | Use |
| --- | --- |
| `read_story("story.md")` | source of plot, dialogue and characters |
| `show_manifest("pages.3")` | see the current state of one page |
| `plan_comic_page(page_num, grid_matrix, panel_plans, page_goal, full_bleed)` | lay out one page |
| `edit_manifest(path, value)` | write one field at a time (beats, lines, goals) |
| `inspect_image("pages/page_03_wireframe.png", ...)` | check pacing and beat-to-box fit before handing off |
| `note_discovery(role, note, situation, tags)` | write down something the next run would otherwise pay to learn again |
| `show_discoveries(role)` | read everything on record for your role |

You have no image tools and no render tool. If you feel the urge to draw something, that is another agent's job.

## 2. Order Of Work For One Page

1. `show_manifest("")` to see which pages exist, then `read_story` for the section this page must cover.
2. Write `page_goal` first: one sentence naming the dramatic turn or page-turn hook. No goal, no grid.
3. Pick a rhythm from §3's table and bend it to the beats, then plan:

Everything in these examples is invented - a warden and a prisoner in a stairwell, nobody from your book. Copy the *shape*: beat type, one clause of action, density. Take every name, place and object from `story.md`, never from here.

```python
plan_comic_page(
    page_num=3,
    grid_matrix=[[1, 1, 1], [2, 2, 3], [4, 4, 4]],
    page_goal="<what turns on this page, in one sentence>; <what the prisoner demands>; <what ignites>.",
    panel_plans=[
        "dialogue_closeup | Wide band: <accused>, eyes hard, calling <the warden> a liar. | light",
        "dialogue_closeup | Wide band: <the warden>, exhausted honesty, why it was really done. | heavy",
        "climax_splash | Low angle: <accused> points at <the warden>, torches blazing. | heavy",
        "slapstick_wide | <the altar> erupts between both of them. Cliffhanger. | light",
    ],
)
```

4. `inspect_image` the wireframe. If a beat is crammed or a panel is dead space, re-plan that page - planning keeps the `lines` you wrote, but once the art exists every change of geometry costs a drawing, so settle the grid here.
5. Write the dialogue **the story gives this panel** - none of it, one line, or a whole exchange - and
   preferably write it into the plan in step 3 as a `lines` list, because a plan is the only moment the
   words are still free to change and `plan_comic_page` measures them against the paper it just cut.
   A panel with no `lines` is not a panel with something missing: comics carry their story in pictures
   and let a few frames say nothing. Do not spread words across every frame to be safe:

```python
plan_comic_page(page_num=3, grid_matrix=..., page_goal="...", panel_plans={
    "2": {"beat_type": "dialogue_closeup", "story_beat": "<the admission>", "dialogue_load": "heavy",
          "lines": ["CHAR_02: <what they admit>.", "CHAR_01: <the reply>."}},
})
```

  Either way, one line at a time after the fact works too, and `edit_manifest` reads each write back
  against the panel it landed in: a named speaker missing from `cast`, or a line dropped into a panel
  labelled `none`, comes straight back as `Worth knowing`:

```python
edit_manifest("pages.3.panels.2.lines.-", '{"speaker":"CHAR_02","kind":"speech","text":"<what they admit>."}')
edit_manifest("pages.3.panels.2.lines.-", '{"speaker":"CHAR_01","kind":"speech","text":"<the demand, in their own words>."}')
```

   If the plan answers that a panel carries heavy dialogue in paper that small, fix it here - span the
   panel across another cell, or split the exchange into two panels. The words are drawn into the art,
   so after the art exists every one of these costs a drawing to find out.

6. Say who is actually on screen. The illustrator draws a reference sheet for every name in `cast`, and the model will draw everyone it is given - list both sisters for a two-hander, and only one for a solo shot even if the other is talking off panel. **An empty `cast` is a correct answer**: a hand, a door, an altar, a corridor and a room are all panels, and a book that puts a face in every frame is a book that never lets one land. The one thing that is a mistake is a panel with a named speaker and nobody in `cast` - the voice would be given to a stranger - and the tool says so when it happens:

```python
edit_manifest("pages.3.panels.2.cast", "CHAR_01, CHAR_02")   # or "CHAR_01" for a solo panel
```

7. Hand off: report the page number, its `page_goal`, and each panel's ID with its `recommended_px` and `frame_px` from `show_manifest("pages.3")`. `recommended_px` is the canvas the illustrator renders and it is bigger than `frame_px` on purpose - the frame gets trimmed out of it, so a `story_beat` that needs something at the very edge of the frame will lose it. Plan the subject inside the middle of the frame.

## 3. Pick a Rhythm, Then Bend It to the Beats

An issue that reads well changes its page shape from page to page. The shapes below are the ones that
carry a story - **pick one, then move its panels about the page to serve your beats.** They are a menu,
not a cage: a span added or dropped is yours to choose. What you must not do is reach for the safe shape
twice in a row, which is how a book starts reading in one rhythm.

| Rhythm | `grid_matrix` | Panels | What it carries |
| --- | --- | --- | --- |
| Bands | `[[1, 1], [2, 2], [3, 3]]` | 3 | Slow, cinematic, equal beats, ~18 in² each. The safest shape there is, and the one an issue drifts into - never use it twice |
| Even grid | `[[1, 2], [3, 4]]` | 4 | Steady dialogue at an even tempo, calm scenes, ~14 in² |
| Wide over two | `[[1, 1], [2, 3], [4, 4]]` | 4 | An establishing band, a two-hander, a closing band |
| Tall spine | `[[1, 2], [1, 3], [1, 4]]` | 4 | Height, falling, a descent - the tall panel takes the `vertical_reveal`, and the three beside it read down the column |
| Tiers with a spine | `[[1, 1, 2], [3, 4, 4], [5, 5, 5]]` | 5 | The workhorse: two wides, a narrow column, a bottom band - every shape on one page |
| Six-up | `[[1, 2, 3], [4, 5, 6]]` | 6 | A rapid exchange, a montage, a fight cut into six: ~9 in² a panel, one line each |
| Half-page above | `[[1, 1], [1, 1], [2, 3], [4, 5]]` | 5 | The climax filling the top half, four small aftermath beats under it |
| Bottom splash | `[[1, 2], [3, 4], [5, 5], [5, 5]]` | 5 | Four small beats then a bottom half filling the page: the page-turn reveal, bottom of the page as the rules ask |
| Nine-up | `[[1, 2, 3], [4, 5, 6], [7, 8, 9]]` | 9 | Montage only, ~5 in² each: one line, a reaction, or a sound in each |
| Splash | `[[1]]` with `full_bleed=True` | 1 | A reveal, a dawn, a page turn - and the cover is page 0, always this shape |

- **The tool counts your rhythms.** It compares the page against every page already planned and, when
  the shape repeats, plans it anyway and says `page 3 is the same page shape as page 2 (1,1 | 2,2 |
  3,3)`. Nothing about a page of stacked bands fails a measurable rule - which is exactly how an issue
  of them gets through - so this is the one number that keeps a book varied. Answer it with another row
  of the table, or accept the repetition out loud when it is the effect you want.
- **4 to 6 panels on a standard page** (`comic_rules.txt` §1), fewer than 4 reserved for splashes and
  reveals, more than 8 cramping the lettering. A page under 4 gets a note for the same reason.
- **A page is read down, not around.** Two vertical panels beside one tall panel only work when the
  reading order cannot be misread: put the dialogue walking down the column, or choose another rhythm.

## 4. Beats Dictate Geometry

- `establishing` / `slapstick_wide`: landscape rows (`box_w > box_h`).
- `vertical_reveal`: tall, spanning rows.
- `dialogue_closeup` / `action_beat`: single cells are fine when the load is `none` or `light`.
- `climax_splash`: at least 2 cells.
- A panel's size decides what it can hold, and the grid is chosen before anyone writes a word, so do the
  arithmetic while it is still free. A page's trim is 6.63 x 10.25 in, so a 3x2 grid gives about 9 in² a
  panel and a 4x2 grid about 7. `plan_comic_page` measures it against what you asked the panel to carry:
  an exchange between two people wants **~9 in²** so both voices read in order, and a panel under
  **~6 in²** is one line, a reaction, an insert or a sound effect - three balloons in that much paper
  cannot be read top to bottom, and the tool says so. Widen the panel across a cell, or cut the page
  into more panels. There is no type size to step down: the lettering is drawn into the picture at the
  size the picture is drawn, so a crowded panel stays crowded.
- Words scale the same way. Every panel is drawn at its printed inches times 220 ppi (`recommended_px`),
  so a full-width panel gets a far bigger canvas than a small one and its drawn lettering stays legible
  at the size the book prints. A page of small panels carrying a big page's conversation is caught here.
- The cover is page 0: `grid_matrix=[[1]]` with `full_bleed=True`, beat `cover_splash`, and describe open sky or haze in the top quarter so the masthead has room.

## 5. Writing Lines

- **Not every panel speaks, and not every panel has anyone in it.** Silence is one of the ways a page
  tells a story: an entrance, a hand finding a latch, a room after someone has left. Decide it from the
  story, then write `dialogue_load: "none"` and leave `lines` and `cast` empty - that is planning, not an
  omission. What the tools will not do is hand you a panel that is quietly half-written: a named speaker
  missing from `cast`, or a panel labelled `none` that has had a line dropped into it, both come back as
  `Worth knowing`.
- `kind` is one of `speech`, `thought`, `whisper`, `shout`, `sfx`, `narrator` - the illustrator draws it as that shape, so choose it deliberately.
- Break a long line with `\n`. The model sets the type it draws, so a line that runs is a line that spills out of its balloon; a few short lines fit one shape.
- Keep a line to what a balloon in a normal-sized panel can carry - roughly 24-32 characters. If it needs more, split it or move the second half into the next panel.
- `sfx` entries are the sound word alone (`"KRAKAA!"`), and `narrator` is caption prose, not dialogue.
- Match `dialogue_load` to what you actually wrote: `none` 0, `light` 1, `heavy` 2-3. It is the number the grid was chosen for, so a panel labelled `none` that receives a line was planned for paper it is not getting.

## 6. Do Not

- Do not call two tools in one reply - one `edit_manifest`, read what it printed, then the next. These
  tools are not queued, so calls issued together race over the same manifest and the last save wins,
  dropping the other write with no error to show for it.
- Do not choose a `grid_matrix` before the beats exist - the tool rejects it, and it is backwards anyway.
- Do not write coordinates or lettering positions; the words are drawn into the art by the illustrator.
- Do not rewrite the whole manifest file; change one path with `edit_manifest`.
- Do not restate panel geometry - `plan_comic_page` derives `pdf_rect` and `recommended_px`.

## 7. Write Down What You Learned

Tool reports you run carry a `WHAT EARLIER RUNS LEARNED` block: what the pipeline already knows about the
page in front of you, put there by the runs that had to find it out the hard way. Read it before spending
a page learning the same thing twice.

When you find something the next run will meet again - a rhythm that reads badly at five panels, a beat
the lattice never supports, a warning that always fires for the wrong reason - write it down with
`note_discovery` before your final answer. Two sentences: what is true, and the move that follows.

- `role` is `page_layout`. Tags decide where the note surfaces, so tag the situation rather than the
  feeling: `grid`, `rhythm`, `splash`, `silent`, `replan`, `few_panels`, a beat type, or the lattice as
  `3x3`.
- Not for what a tool already says, what this skill already says, or what only this issue knows - that
  belongs in the manifest, where the rest of the book can see it.
- Never paste a long finding into your final answer instead. Long answers get truncated on the way out,
  and half a lesson reads exactly like a whole one.
- Repeating a note you did not write changes nothing but its tally; if a note is wrong for the page you
  are planning, write the correction and say what it corrects.
