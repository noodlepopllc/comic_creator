---
name: klein4b-prompting
description: Generate and edit consistent comic character reference sheets and multi-reference comic panels using FLUX.2 Klein 4B (`generate_image`, `edit_image`, `inspect_image`, `copy_workspace_file`).
---

# FLUX.2 Klein 4B Comic Art Skill

## 1. Strict Render Budget & Anti-Loop Rules

- **One `edit_image` pass per image, then stop.** An edit is not a brush, it is a re-synthesis: under the 8-step LoRA a single pass moves 8.6/255 of every pixel it was told to leave alone and adds 11% frame-wide high-frequency grain; the second pass moves 14.6/255 and adds 33%. That grain is the plastic, crunchy look a degraded panel has - detail metrics go *up* while the picture gets worse. So: one edit pass, and if the panel still needs something, the next attempt is a **fresh take** - rewrite the prompt and `generate_image` a new frame - never a second edit of the same art. If what is left after one pass is cosmetic, accept the image and move on.
- Never call `edit_image` to copy or reproduce unchanged: never run `"Reproduce this exact panel unchanged"` through Klein 4B. Use `copy_workspace_file("pages/page_XX_panel_YY_raw.png", "pages/page_XX_panel_YY_final.png")` to promote an approved image without wasting a GPU render.
- Never generate text or JSON files with image tools: `generate_image` and `edit_image` are strictly for `.png` artwork, never for creating `comic_manifest.json` or documents.

## 2. Tool Rules (`generate_image` vs. `edit_image`)

- **One tool call per reply.** Issue one `generate_image`/`edit_image`, wait for its report, then decide the
  next call. The image server is one model on one GPU with no request queue behind it, so two renders asked
  for in the same reply are two claims on the same weights: the loser comes back empty, times out, or writes
  over the other's file. The same holds for the `edit_manifest` calls around a render - record `baked_text`,
  read the confirmation, then promote; batched, the promote can arrive before the answer exists.
- New images from text only (`generate_image`): use `generate_image(prompt, output, width, height, seed)` when creating initial character reference sheets (`refs/char_01`) with no input images. Do not pass `images` to `generate_image`.
- Reference-guided panels and edits (`edit_image`): use `edit_image(prompt, images, output, width, height, seed)` whenever referencing character sheets or editing an existing panel. Pass `images` as a comma-separated string of `.png` paths (for example, `"pages/page_01_panel_01_final.png, refs/char_01.png"`).
- **Render every panel at its own `recommended_px`.** It is in the manifest (`show_manifest("pages.1.panels.2")`) and it is deliberately *bigger* than `frame_px`, which is the size the panel occupies on the page. Draw larger than the frame on purpose: the frame is trimmed out of the drawing, so the edges are meant to be sacrificed and the middle is meant to survive. Use the numbers exactly - they are a multiple of 16 that keeps the panel's own aspect ratio, so "rounding" 1232x368 to 1152x640 turns a 3.3:1 strip into a 1.8:1 one and costs you half the drawing.
- Draw at any other ratio and the trim has to eat real content. `render_comic_page` never stretches, keeps the top of a drawing and gives up its bottom (heads are at the top, feet are not), and reports `art is 1024x512 but this panel is 0.62:1, so 69% of it was cut off the bottom - redraw at [1152, 896] px`. Treat that note as a failed panel: redraw at `recommended_px`. If the two numbers describe opposite orientations (`that is the orientation, not a size problem`), you swapped width and height.
- Base output path only: always pass `output` without a file extension (`"refs/char_01"`, `"pages/page_01_panel_01_raw"`). Both tools append `.png` automatically.
- Full-bleed: end every prompt with `"full bleed edge to edge artwork, no white border, no comic frame, no watermark"`.
- The lettering is part of the picture. A panel's `lines` are drawn into the art as speech balloons, thought clouds, narrator boxes and sound effects, in clean legible lettering, with clear paper around them. Only a panel planned with `dialogue_load: "none"` and no `lines` asks for no lettering - say **no lettering, no balloons, no caption boxes** on that one, and mean it: a balloon drawn into a wordless panel has no words to fix it.
- When the setting itself is written with writing in it - runes on a dungeon wall, a carved altar, temple inscriptions - say so in the prompt as **abstract symbols, not letter-like glyphs**: `"the wall markings are abstract angular glyphs, not letters or an alphabet, and nothing in the picture spells a word"`. Name the runes as runes and the model carves two columns of believable type down both sides of the frame, which is the one thing that costs an edit pass on every panel of that location.

## 3. Stage 1: Character Reference Sheets (`refs/<char_id>.png`)

- Generate at `width=1536, height=1536`. A sheet is drawn once and read by every panel that character appears in, so it gets the biggest square the model takes - face detail the panels can borrow.
- **Use this prompt verbatim**, substituting only `[style_bible]` and the character's own description. Do not add rows, columns, close-up busts or extra viewpoints: a layout you invent is a layout the model has to guess at, and the sheet comes back as a face study over four full bodies that do not match each other.
  `"[style_bible], character reference sheet of [detailed age, face, hair, signature outfit, colors], front view and back view standing side by side on a plain neutral light grey background, full body, identical pose and scale in both views, clean sharp details, full bleed edge to edge artwork, no white border, no comic frame, no lettering, no watermark"`
- **A sheet is never edited.** `edit_image` on a sheet re-synthesises the whole picture, which is exactly what makes a sheet come back muddy with a drifted face: a bad view is not a local defect you can paint out. Fix a sheet by rewriting the prompt (say what the view must show, name the outfit per side) or by changing the seed, and `generate_image` a new one. Saves of the form `refs/lindsy_back_fix.png` are the symptom of the wrong tool.
- `generate_image("refs/<char_id>", ...)` lands at `refs/<char_id>.png`, and that is the path the manifest records in `characters.<id>.ref_image`. Never copy a sheet to another name or extension to "finish" it: the sheet at its own path is the deliverable, and a `.jpg` twin is a lossy copy of the same pixels that the next panel may pick up by accident.
- **Draw the back, not just the front.** A sheet with only a front on it is a sheet the model can only obey one way: on a panel whose figure is turned away it copies what it was shown and paints a frontal torso under a head facing elsewhere, which is the twisted-figure bug, and it costs an edit pass to untwist. Put front and back side by side in the same pose so the two agree, and pass that sheet on any panel where the figure's back is to the camera - it is the only reference that says what the back of the outfit looks like.
- **Name the outfit twice, once per side.** `characters.<id>.prompt_descriptor` carries both: `"front: crossed-strap silver crop and mini skirt; back: bare back with the straps crossing between the shoulder blades, hem falling to mid-thigh"`. A panel that sees the figure from behind takes the back half and says **seen from behind, only the back of the outfit is visible**; describing front-only garments (neckline, cleavage, a front closure) on a turned figure is what makes the renderer put a chest where the camera says there should be a spine.
- Call `inspect_image("refs/<char_id>.png", ...)` to verify clear facial features, outfit consistency **between the two views**, and that the back view is really a back view, before using it in panels.

## 4. Stage 3: Multi-Reference Panel Generation & Seed-and-Edit Chaining

### Character Identity and Trait-Bleed Lock

- **Pass the panel's `cast` and nothing else.** `show_manifest("pages.2.panels.3")` lists the characters on screen; resolve each id through `characters.<id>.ref_image` and pass exactly those sheets: `images="refs/char_01.png"`. A reference sheet is an invitation - the model will happily draw everyone you give it, so passing `char_02` for a one-hander costs you an edit pass to remove her. If `cast` is empty, fall back to the `speaker` fields in `lines`; if that says nothing either, ask the director rather than guessing with the whole roster.
- If an edit pass had to remove an uninvited character, say so in your report and re-check the panel's `cast` - that is a data problem, not a drawing problem.
- Bind each character's hair and outfit explicitly to their screen position (`left`, `center`, `right`) so hairstyles do not bleed across characters (for example, `"boy in center with short neat sandy brown hair, girl on left with twin red pigtails, girl on right with sleek black bobcut"`).
- **Say which side of her the camera sees, and describe only that side.** A figure seen from behind gets the back half of the descriptor, the words *head, shoulders, back, hips, legs and feet all pointing the same way, away from the viewer*, and a sentence ruling the front out (`nothing on the front of her body is visible: no neckline, no cleavage, no front seam`). An outfit named by its front half on a turned figure is how a panel grows a chest facing the camera while the head looks at the horizon - and the fix is the wording, not the drawing.

### Draw for the Trim, Then Record the Faces

- The frame is cut out of the middle of what you render. Keep every face, hand and story-critical prop inside the middle 80% of the canvas and let the outer band be plain, continuable background - that band is the bleed the trim removes. Nothing important may sit within 8% of an edge.
- Keep the top ~15% quiet (sky, ceiling, wall, haze): that is where the narrator boxes and the balloons go, and it is the same rule the cover follows.
- Say only what fits the band. A panel is a window cut out of what you render, and a thin panel (anything wider than about 2:1) has room for **heads and shoulders and nothing else**. If the prompt names denim cutoffs, a hemline, a held instrument, the model paints them and the heads get pushed to the border - the garment and the lettering room are competing for the same pixels, and the garment always wins. Costumes and props live in the character sheets and in the panels that are tall enough to show them.
- After promoting a panel, say where the faces are, in 0-100% of the panel, one entry per face:

```python
edit_manifest("pages.1.panels.2.face_boxes.-", "34, 8, 62, 42")
```

  These rectangles are where the lettering must not go: you are drawing the balloons, caption boxes and sound effects, so keep them on the clear paper the boxes leave you, not across a face. A head turned away from the reader is not a face - put `, back` on the end of its entry (`"48, 12, 74, 40, back"`) - and treating the back of a head as a face is how an over-the-shoulder shot ends up with nowhere to put its words. A panel with no `face_boxes` is a panel whose geography nobody recorded, so the next take and the page's briefing both have to guess.

### Scene and Background Continuity

- For panels 2 through N in the same location, pass the previous approved panel first in the comma-separated string alongside the character sheets: `images="pages/page_01_panel_01_final.png, refs/char_01.png"`.
- Prompt pattern:
  `"[style_bible], keeping the exact room interior, lighting, and character outfits from the first reference image, show a [new camera shot and angle] where [character action and expression]; letter the panel as you draw it: [the panel's `lines`, each in its own balloon, with clean legible lettering], clear paper behind every balloon, full bleed edge to edge artwork, no white border, no comic frame, no watermark"`.
  Quote the panel's `lines` **verbatim** in the prompt - a paraphrase in the art is a line nobody wrote, and drawn-in words cannot be re-set afterwards. Keep them away from the faces recorded in the panel's `face_boxes`.

### How Many People Are In It (the count that catches a duplicate)

A panel drawn from two sheets sometimes comes back with three people in it, and a duplicated character is
the single most damaging thing a generator does: the reader sees two of the same woman and reads the book
as broken. The pipeline catches it with arithmetic, so do not settle it by eye alone:

- **`cast` is the expected number.** Two names, two people. Say the number in the prompt as well as the
  names, and close it: `"exactly two people appear in this panel: Alora at left in the burlap dress, Quin
  at right in the red gown; no other people, no duplicates or reflections of either"`. A crowd is the one
  exception, and it is still data - name the extras as background figures, never as a third lead.
- **Ask the model to name, not to count.** It cannot count fingers, and it does not have to: characters
  in this book were designed to look nothing like each other, so *who is in the frame* is answerable and
  *how many* is derived from that.

```python
inspect_image("pages/page_01_panel_04_raw.png",
  "Name every person in this panel by their description: the blonde in the burlap dress, the black-haired "
  "woman in the red gown with the iron crown. Does any of them appear more than once anywhere in the "
  "frame, including at the edges, in a doorway, as a reflection or as a second copy of the same face? "
  "Answer with the list and yes or no.")
```

- **Record every head you can see** as `face_boxes` (`, back` for a head turned away). That list is both
  where the lettering must not go and how the tools count bodies, so an unrecorded head reads as an empty
  panel: `copy_workspace_file` refuses to promote a panel whose recorded heads and `cast` disagree, and
  names the fix.
- If the extra bodies really are not cast members - guards at a door, a corpse on the steps, a crowd in a
  hall - say so once and the count stops asking: `edit_manifest("pages.1.panels.4.extra_figures", "two guards at the door")`.
- A disagreement is usually a **data** problem, not a drawing problem: the panel needed a name in `cast`
  that the scene actually contains. Fix the `cast`, then take a second take that names everyone once -
  that is cheaper and cleaner than editing a person out of a finished drawing.

### Anatomy Check Before Promoting (every panel)

- Ask the question a reader would answer, not one a model is bad at. A vision model cannot count fingers and will tell you confidently that a perfectly drawn hand has six of them, and it reports the hand at the far edge of the picture with the same confidence as the hero's face. Asking it to "count the hands and report any with the wrong number of fingers" therefore rejects good art constantly, and a rejected panel is not free: the replacement is usually worse somewhere else.

```python
inspect_image("pages/page_01_panel_03_raw.png",
  "You are the art director deciding whether this comic panel goes to print. Name only mistakes a reader "
  "would notice at a glance at print size: an extra or missing arm or leg, a limb attached to nothing or "
  "growing out of the wrong body, two heads on one body, a face doubled or smeared, a character who is "
  "not the one described. The one background thing you MUST report: any speech balloon, thought cloud, "
  "narrator box or sound effect whose lettering is gibberish, misspelled, unreadable or empty, and where it is; "
  "and any word in the picture that is not one the panel was given. Do NOT "
  "report marks that belong to the world instead of the comic - runes, carvings, a mural, a sign, a "
  "crest - and do NOT report how many fingers a hand has, hands that are merely small, far away or "
  "partly hidden, cloth, hair or other background details. If you would print it, answer 'clean'.")
```

- Write the verdict into the panel so it outlives the conversation: `edit_manifest("pages.1.panels.3.qc_flags", "[]")` when clean, or **one** entry for the single most visible problem: `edit_manifest("pages.1.panels.3.qc_flags.-", "extra arm on the right figure")`. Two entries only when there are two gross structural errors; a panel with three flags usually means the check was asked the wrong question.
- One flag buys **one** edit pass, aimed at exactly that anatomy (`"the woman has exactly two arms; remove the extra limb and keep the pose, faces, lighting and background identical"`). If the flag survives that pass, accept the panel, leave the flag in the data, and assemble the page with it: a hand that looks odd in a corner is a worse problem than a page that never got finished.
- A flag never blocks assembly. Promote the panel, build the page, and come back to the art only if the page is otherwise done - `qc_flags` are a list of debts, not a gate.
- A redraw at `recommended_px` is for a panel missing a limb, growing a second one, or carrying the wrong character - and for nothing a smaller edit could reach. Never a third edit pass, and never for fingers.
- `render_comic_page` repeats your `qc_flags` on every render of that page and `merge_comic_pdf` lists them again at the end of the issue, so a debt follows the panel into the book instead of vanishing with your context.

### The Lettering Is the Art (and `baked_text` is what you checked)

The panel's words are drawn by the model, so the picture is the only place lettering exists and nothing downstream can fix it: there is no re-setting the type, no re-placing a balloon, no second layer to put on top. What you write into `baked_text` is what the page will say.

- Ask the print question above and record the answer on the panel:

```python
edit_manifest("pages.1.panels.3.baked_text", "clean")
edit_manifest("pages.1.panels.3.baked_text", "empty balloon at the left, gibberish balloon at the right")
```

- `copy_workspace_file` refuses to promote a panel with no answer, so the question cannot be skipped by an agent that simply forgot to look. A panel that was given dialogue answers with what it drew (`"two speech balloons, one caption box"`); a panel that was given none answers `clean`, and a wordless panel that arrived with a balloon in it is a redraw, not a lettering job.
- Gibberish, a misspelling, an empty balloon and a balloon over a face are all drawing problems and take **one** `edit_image` pass at the panel's own `recommended_px`: name the balloon, quote the line it should carry, and ask for the figures, poses, lighting and background to stay identical. Then ask again and record what it says now.
- **Set dressing is not lettering.** Runes carved on a dungeon wall, a mural, a shop sign, a stamped crest belong to the world the story is in, not to the comic's typography - answer `clean` for them and promote. Do not spend an edit pass painting over furniture: the gate lets a `baked_text` answer that names only setting marks straight through, because a run that erases runes panel after panel finishes no page at all. If the location genuinely reads better with abstract symbols, fix it in the prompt (§2), not in the art.

### Second Take (a panel's `redraw` is addressed to you)

When a panel's lettering cannot be read off the drawing - balloons over faces, type lost in detail, words crammed into a corner - the panel carries a `redraw` instead of a complaint, and `ask` says what to change. The scene is usually fine; it is staged where the words cannot live.

- Move the window before you move the picture. The panel was drawn bigger than its frame, so a different `frame_win_pct` is a different composition at zero cost: the render note tells you how many pixels of canvas sit outside the frame. Only when that slack is used up do you ask for another take.
- On a thin panel, the right second take is the **square**: render the scene at the panel's `fallback_px` (equal sides, so the model composes a person instead of a letterbox) and then cut the frame band out of it with `frame_win_pct`. The band's height is the panel's aspect, so the frame ends up exactly the planned size - the drawing just has air around it now, and the air is where the words live.
- Otherwise same shot, different staging: a **fresh take**, not an edit. Re-staging throws the panel's pixels away by design, and an edit pass throws them away anyway while adding grain (§1) - so `generate_image` the same shot at the same `recommended_px` with the cast sheets as references, and say in the prompt what the frame should be: "same moment, figures moved toward the lower left, the upper band left as plain wall and fog". Nothing else changes - a second take that redraws the scene is a different panel.
- A fresh take has nothing but its prompt, so **everything the prompt leaves out is free to change.** A redraw that fixed a handshake and quietly changed the costumes, or flattened the deep reds the neighbouring panels are built on, has traded one error for two. Carry the page into the prompt: put the previous approved panel of the page FIRST in `images`, ahead of the cast sheets (§Scene and Background Continuity), say the room, lighting, palette and outfits carry over from it, quote `style_bible` and `location` verbatim, and name each costume from `prompt_traits` rather than trusting a sheet to hold it.
- Then compare the take with a neighbour on the page before promoting it, and ask about costumes, palette and rendering style by name. Drift is not cosmetic: it is the same class of error the redraw was ordered to fix, so it keeps the panel open and buys another take.
- Use the bleed. `recommended_px` is ~20% bigger than `frame_px` on purpose, so the figures can be pushed a good quarter of the way across the frame while the shot itself stays identical. That margin is what makes a second take cheap; do not re-frame, just re-place.
- A second take goes through the same checks: the print question, the `baked_text` answer for the lettering it drew this time, and `face_boxes` re-recorded for wherever the faces ended up. A head turned away from the reader is not a face - `"48, 12, 74, 40, back"` - and counting the back of a head as a face is what makes a panel get redone for nothing.
- Promote with `copy_workspace_file`, then `render_comic_page`. A `redraw` is data, so it survives until you delete it: once the page reads clean, `edit_manifest("pages.1.panels.4.redraw", delete=True)`.
- A `split` on the same panel is not yours: it means the panel is carrying two beats of dialogue, and no picture can hold them. That goes back to `page_layout` to cut the page.

### Targeted Image Editing

- Inspect every `panel_XX_raw.png` with `inspect_image`.
- If framing is good but a pose, expression, eye-line, or missing prop needs fixing, call `edit_image` with `images="pages/page_XX_panel_YY_final.png"` - **that panel's own image and nothing else** - describing only the specific correction, saving to `pages/page_XX_panel_YY_raw`. **One pass** (§1): the pass either lands or the panel wants a fresh take.
- **Never re-pass the character sheets into a fix.** The sheets are how the panel was drawn in the first place; in an edit request they tell the model to re-synthesise the entire frame instead of leaving the untouched pixels alone, and every pass costs a little more of the picture. Two fixes aimed at one panel with the sheets attached is how a good panel becomes mud - and if a second pass is needed, that is a `redraw` at `recommended_px`, not a third edit. The server trims the extras and logs that it did, so a forgotten sheet costs quality once rather than every time.
- Once approved, call `copy_workspace_file("pages/page_XX_panel_YY_raw.png", "pages/page_XX_panel_YY_final.png")` to finalize the panel.

## 5. Cover Art (page 0, panel 1: `pages/page_00_panel_01_raw.png`)

- The cover is just page 0: `plan_comic_page(page_num=0, grid_matrix=[[1]], ..., full_bleed=True)` gives one full-trim cell whose `story_beat` is the cover concept and whose `recommended_px` is `640x960`.
- Render at exactly that `recommended_px`. Any other aspect ratio gets stretched onto the 6.625 x 10.25 in trim.
- Pass the featured character sheets first, and one approved interior panel for style continuity: `images="pages/page_02_panel_03_final.png, refs/char_01.png, refs/char_02.png"`.
- Prompt template (use the cover panel's `story_beat` verbatim):
  `"[style_bible], comic book cover illustration, [story_beat], dramatic hero composition with the cast grouped low in the frame and open sky across the top quarter, rich rim lighting, full bleed edge to edge artwork, no white border, no comic frame, no lettering, no title, no logo, no watermark"`.
- Never ask the model for the title, issue number, price or tagline: the masthead is `page_elements` data that `render_comic_page(0)` draws. If it bakes type into the cover anyway, spend your one edit pass (§1) on `"remove all text, letters and logos, keep everything else identical"`.
- Keep the top ~20% of the frame as open sky, haze or skyline: that is where the masthead and tagline land. Same for the bottom strip behind the badge.
- Inspect `pages/page_00_panel_01_raw.png` with `inspect_image` (one edit pass, §1), then `copy_workspace_file("pages/page_00_panel_01_raw.png", "pages/page_00_panel_01_final.png")`.

## 6. Write Down What You Learned

`inspect_image` and `copy_workspace_file` carry a `WHAT EARLIER RUNS LEARNED` block: what the pipeline
already knows about reference sheets, panel drawings and this kind of frame, written by the runs that
spent the renders finding it out. Read it before paying for the same lesson again.

When a drawing teaches you something the model will do again next issue - a phrasing that fights it, a
pose that always comes out with an extra limb, a location that reliably grows a duplicate figure - write
it down with `note_discovery` before your final answer. Two sentences: what the model does, and the
prompting move that stops it.

- `role` is `illustrator`. Tag the situation: `character_sheet`, `reference`, `panel`, `raw`, `final`,
  `anatomy`, `hands`, `costume`, `model`, `seed`, `bleed`, `two_hander`, `wide`, `closeup`.
- A defect you found in one drawing is a `qc_flags` entry on that panel (data, this issue). The reason it
  happened, phrased so the next panel avoids it, is the discovery. Write both when both are true.
- Not for what the tool report already says, and not for one drawing's luck - "this seed came out odd" is
  not a lesson, "a wide frame with one standing figure grows a second copy at the far edge" is.
- Never paste a long finding into your final answer instead. Long answers get truncated on the way out,
  and the next illustrator never sees them.
