---
name: comic-lettering
description: Place and fix all page text - speech, thought, whisper, shout bubbles, sound effects and narrator boxes - by turning panel `lines` into positioned `elements` with place_panel_text, which scores the whole panel, then one render to check it.
---

# Comic Lettering Skill

You own **where words go and how they look**. The words themselves are already written by the layout agent in each panel's `lines`; never rewrite their wording, spelling or line breaks. One page at a time.

## 1. Your Tools

| Tool | Use |
| --- | --- |
| `place_panel_text(page, panel)` | **the first call on every panel.** Scores the whole panel and writes every `rect_pct`, `tail_tip_pct`, `font_size` and line break into `elements` |
| `show_manifest("pages.2.panels.3")` | read that panel's `lines`, and the `plan` behind any placement |
| `render_comic_panel(page, panel)` | check one planned panel: verdicts, notes, and where the lettering landed |
| `render_comic_page(page_num)` | assemble the page, once every panel on it is finished |
| `overlay_bubble_grid(panel, grid_out)` | the 0-100% ruler, for what the planner does not place: an SFX's `start_pct`, a mouth nobody recorded |
| `inspect_image(image, prompt)` | read a rendered preview |
| `edit_manifest(path, value)` | nudge exactly one number the plan got wrong |
| `note_discovery(role, note, situation, tags)` | write down something the next run would otherwise pay to learn again |
| `show_discoveries(role)` | read everything on record for your role |

Never use image generation tools, `plan_comic_page`, or `merge_comic_pdf`.

## 2. The Numbers the Book Is Held To

[`comic_rules.txt`](../../comic_rules.txt) is the house reference for layout and lettering conventions, and the tools enforce the parts that can be measured. The counts that decide whether copy is acceptable:

- **25–35 words per bubble.** Over 35 is a verdict: split it into two linked bubbles, one idea each.
- **50–75 words per panel.** Over 75 the panel gets a `split` naming which lines stay and which move to the next panel. Between 50 and 75 you are at the top of what one image should carry.
- **Gutters 10–14 pt** (`plan_comic_page.GUTTER = 12`), **4–6 panels a page**, and **clear air in the top 25–35%** of the panels that carry words for the lettering — that last one is the illustrator's job, so ask for it in the draw, not in the lettering. A panel with no `lines` needs no headroom, and asking for air in a wordless panel wastes the composition the story asked for.
- Bubbles read **top to bottom, then left to right**; tails never cross; a tail points at the mouth and stops just short of it.

Word counts are recorded on each panel as `words`, so a pass over the manifest shows the whole issue's density without rendering anything.

## 3. Two Rules, One Planner

**Two rules, one freedom.** The whole layout is governed by: **never hide a face**, **never obscure a word** (anyone's - a bubble's rim may cross another's, its type may not). Hiding is the test, not touching: a shape's body may sit over about a third of a `face_boxes` rectangle, and the tail is never counted because it ends at its speaker by definition - lettering that keeps a mile of air around every head looks like a page that gave up on its drawing. The freedom that makes both rules fit in a tight panel: **shapes may hang off the frame and be clipped**, which is normal comics lettering and never cuts type because the panel page clips the shape, not the words. Try those three and the panel almost always works.

**A verdict is the only thing that asks for work.** `Verdicts:` and `NOT LETTERED` mean fix it. On a panel that comes back with `No verdicts - this panel is lettered clean`, anything after `NOTES, no action needed` is a description of how the solver got there - true, and worth a look some other day, but never a reason to render the panel again. A clean panel is finished: go to the next one.

When no arrangement satisfies both rules, the lettering is not the problem - the drawing is. The panel then carries a `redraw` request naming the zones the words need; that goes back to the illustrator for a second take (same scene, slightly different pose, figures moved away from those zones), not to another game of bubble musical chairs.

**Placement is arithmetic, not eyeballing.** `place_panel_text(page, panel)` turns the panel into a 100x100 field of costs - the middle of a face the dearest cell there is, the rim of the head dear, the shoulders cheap, empty background the cheapest - then tries these words at every width the frame can hold, from a wide short bar to a narrow tall column, and writes the box, the tail and the line breaks that cost the panel least. It measures the copy in the points the panel *prints* at (7.5 pt across a 135 pt panel is not the same shape as across a 282 pt one) and refuses any box that would sit on more than a third of a face or write across a bubble already placed. What it decided is on the panel as `plan` - score, lines, shape, tail length - so a placement can be argued with a number instead of a memory.

Say what you want changed by changing the data, once:

- `side`: `"left"` or `"right"` - which side of the speaker's head the bubble sits on, for when the speaker's geography across the page says so.
- `direction`: `"above"` or `"below"` - the same question vertically. On a close-up where the head fills the frame, an above bubble always drags its tail down the face; `below` is the fix and a tip nudge never is.
- `tail_tip_pct` - an authored mouth. It is honoured wherever it is one of the head's legal tips, and ignored where it would put the tip in the middle of a face.
- `font_size`, `max_chars` - ceilings you may lower. The planner already treats `font_size` as one.

`rect_pct` still works as a manual override for anything you must place by hand; when you supply it, you own the fit.

**The shape is part of the answer.** The same words can be a two-line bar or a seven-line column, and the shape is chosen by cost, not by what the line looked like when it was written: a sentence does not have to stay on one line, so a narrow column that fits between two heads is a real option and is scored like one. What the planner chose is recorded in `plan.line_breaks`, and the render prints exactly those breaks - so a preview that re-breaks the copy means the box under the plan was edited, and re-running `place_panel_text` is the fix rather than nudging twice.

## 4. Lettering One Page

1. `show_manifest("pages.2")` and read every panel's `lines`. A panel with `lines` and no `elements` is what you are here to fix.
2. `place_panel_text(2, panel)` on each of those panels. It reads the panel's `face_boxes`, its art's ink and the bubbles already on the page, and writes every `rect_pct`, `tail_tip_pct`, `font_size` and line break. Read its report - it says what each choice cost, and if a line has no room it says so instead of cramming it.
3. `render_comic_panel(2, panel)` **once per panel.** That is the whole experiment: the plan and the render measure the panel the same way, so a planned panel comes back clean or tells you exactly where it is short of room.
4. Act on verdicts. A note is the report explaining itself, not a request - see §3.
5. `render_comic_page(2)` once every panel on the page is finished, then `inspect_image("pages/page_02_preview.png", ...)` and read the page as a reader does: top to bottom, left to right, one bubble's tail pointing at the head that owns it.

`overlay_bubble_grid` is for the parts the planner does not own: an SFX's `start_pct`/`path_end_pct`, or a mouth nobody recorded on a panel whose `face_boxes` are missing. Grid the **preview**, not the `_final.jpg`: the preview is exactly the frame, and every percentage you write is a percentage of the frame. On the `_final.jpg` the ruler spans the bleed too, so a mouth you read at `x:40` is at `x:37` in the frame.

## 5. Shape Per `kind`

What you author per line, and what `place_panel_text` then works out. `tail_tip_pct` is only needed when the panel has no `speaker`/`face_boxes` for the planner to aim at; `direction` and `side` are the two hints worth spending.

| `lines[].kind` | `style` | What to set (`rect_pct` comes from the planner) |
| --- | --- | --- |
| `speech` | `speech` | `tail_tip_pct` 3-5% past the mouth, `direction` (`above`, `above-left`, `above-right`, `below`), `font_size` 8-9 |
| `thought` | `thought` | `tail_tip_pct` for a puff trail to the head, or `center_pct` to park the cloud in open space |
| `whisper` | `whisper` | as speech, dashed outline, `font_size` 7-7.5 |
| `shout` | `shout` | `tail_tip_pct` at the mouth, `font_size` 11-14; the burst grows itself |
| `sfx` | `sfx` | `center_pct` for one word, or `start_pct` + `path_end_pct` to run it along a curve; `font_size` 16-28, `rotate`/`angle` a few degrees, `outline_color` `[0,0,0]` so it survives busy art |
| `narrator` | `narrator` (drawn as a caption) | `corner`: `top-left`, `top-right`, `bottom-left`, `bottom-right`; `font_size` 8-9. The corner is a preference, not a cage: the tool starts there and then looks at the drawing, so a corner the art fills gets the box placed on flat art elsewhere in the panel instead. Omit `corner` entirely to let it choose without being told twice |

Page-level narration, headers, footers and the cover's masthead/badge/credits go in `page_elements` instead of a panel's `elements`; there `rect_pct` is a percentage of the whole page.

## 6. House Style, And The Numbers Behind It

- **Typeface:** bubbles, captions and narration print in **Comic Sans**; `sfx` and `shout` step up to **Comic Sans Bold** by themselves. Override one element with `font`/`font_path`.
- **Case:** printed lettering is uppercase, applied by the renderer, so `lines` may stay lowercase. `"case": "as_written"` keeps one element's own capitalisation.
- **Line length:** leave `max_chars` out and let the width of the panel choose it. Set it only for a deliberate rhythm; it caps characters per line, so a small number forces tall narrow bubbles and smaller type. Never reword to fit.
- One line of type costs `font_size x 1.685` in height, plus `font_size x 1.394` per extra line. The renderer pays that bill exactly; ask for less and MuPDF draws *nothing at all*.
- **A shape hugs its words.** At the size you asked for, the renderer tries several line breaks and keeps the tidiest box that fits inside the budget (62% x 42% of the panel for a bubble, 72% x 34% for a caption) - so a two-word bark gets a small bubble and a long speech gets a bigger one, instead of every bubble inflating to the same ceiling. `font_size` is only a ceiling: if even the tidiest box is too big, the type steps down toward 7 pt before the box grows, and the note says `type set 10.5 -> 8.18 pt to keep the shape small`. A thought cloud reserves room for its puffs, so its box looks smaller but its ink lands inside the same budget.
- **Bubble type is a diamond: short, long, short.** The renderer re-cuts the breaks so a bubble's words taper - short first line, longest in the middle, short last line - because the eye returns to a centre instead of to a margin, which is why it reads faster as well as looking drawn. It moves breaks and nothing else: the same words in the same order, never a line wider than plain wrapping needed, and it is shaped *inside* each authored line, never across one, since a break you wrote is a breath. It keeps the number of lines the words already needed when the shape fits in them and pays exactly one line more when it does not. One- and two-line settings are left alone (a two-line block already tapers), and a caption, a narrator box or an SFX stays a rectangle of type on purpose. When copy genuinely cannot be cut into a diamond, it is set as an even block rather than a wedge with one word stranded at the bottom - that is not a fault and needs no action: the words are the words.
- `rect_pct` boxes are the exception you might regret: the words are packed into them, and if they still cannot fit, the box is grown downward and the note says by how much. A word is never dropped, but a grown box can cover art.
- **A bubble belongs to its speaker's side of the frame.** The renderer parks it against the edge the mouth is on, not in the middle of the panel: readers keep the two speakers exactly where the drawing put them, and a bubble floating dead centre between two faces belongs to nobody. Which side the `tail_tip_pct` is on decides; `"side": "left"` or `"side": "right"` forces it. Pick the side once per character and keep it for the scene, so the geography of the conversation never flips.
- **Dialogue walks down the page.** A bubble is never placed back above the one before it on the same side, so author `tail_tip_pct` in the order the lines are spoken. A reply from the other side of the frame may sit level with the line it answers - that is one row, and rows read left to right.
- **A tail makes its speaker obvious.** It does not have to touch the face - a tip that lands beside a head, or a tail whose line runs into one, is ordinary correct lettering, and chasing the lip wastes the panel's air. The render only names the two ways a tail can stop belonging to anybody: it points at empty space with no head anywhere along it, or it ends in the strip between two heads where either person could be speaking. It says so as `the tail of '...' points at nobody - the nearest head is at [54, 15] ... end its tail_tip_pct beside that head`, and that single edit is the whole fix, because nothing else here looks at tails: a bubble can pass every other rule and still belong to nobody. Two bubbles spoken by the same character must both end at the *same* head - if the note says their tails end at two different heads, move one or give the line to the other speaker.
- **Half the panel is the most speech bubbles may cover.** Above that the panel is two beats wearing one frame and gets a `split` request naming which lines stay and which need their own panel: that goes back to the writer, not to another round of nudging. Between a third and a half you just get a note that the art is carrying a lot of words.
- **Flat art is free art, faces are not.** The render reads the panel's own pixels - which cells are a bare wall, fog or sky and which are packed with line - and uses that for two things only: a narrator box whose authored corner sits on a body moves to the flattest slot the panel allows and says so, and a bubble that already has to slide takes the flatter of two equally close slots. It is a preference, never a rule: a face outranks a flat patch every time, nothing moves further to find quiet, and a panel of flat art is lettered exactly where it was authored. When the tool reports `the caption left its authored 'top-left' corner for the flatter art at top-centre`, that is a *decision it made about your data*, not a fault - settle it permanently by deleting `corner` so the tool chooses on its own, or by asking the illustrator for art that leaves the corner open.

- **Never hide a face.** The illustrator records where faces are in each panel's `face_boxes`, and a face outranks everything else in the layout - but the rule is about *hiding*, not about touching. A shape's body may sit over about a third of the box (`shapes.FACE_COVER_MAX`) and the tail is never counted, since it ends at its speaker by design; a rim clipping a cheek is ordinary lettering, and the solver is allowed to use that space instead of exiling every bubble to the far corner. If a note says `'...' covers 62% of the face at [..]` or `sfx '...' covers 55% of a face`, the fix is your data: move `tail_tip_pct`/`center_pct`, walk the `sfx` along the panel edge, or split the line across two bubbles. If the panel has no `face_boxes` at all, ask the illustrator to add them rather than lettering blind. A head turned away from the reader carries no expression to protect, so it is recorded as `"48, 12, 74, 40, back"` and lettering crosses it freely - that is how an over-the-shoulder shot has always been lettered, and guarding it is how a finished panel gets redrawn for no reason.
- `'...' shares the panel edge with a neighbour` means the words need more of the panel than the panel has: split the line across two bubbles, shorten it, or ask for another panel. Overlapping rims look wrong but read fine; a hidden face never does.
- `placed_pct` is written back after a render: read it, never edit it.
- Cover type gets its own treatment: `font: "comicbd"` with `font_path` to a bold TTF, `outline_color` `[0,0,0]` and `outline_width` 2.5, plus a scrim (`caption` with `"text": ""` and `fill_opacity` 0.25-0.35) when the art is busy.

## 7. The Loop That Fixes Overflow

```
place_panel_text(page, panel)  ->  render_comic_panel(page, panel) once  ->  verdicts only
```

| Note or symptom | First move |
| --- | --- |
| `no shape of these words ... split the line into two bubbles` | the planner priced every width and none keeps the faces clear: split the line into two linked bubbles in `lines`, or shorten it. Do not hand-place what arithmetic said has no room |
| `the authored line breaks run wider than the box` | the box under a `plan` was edited, so the plan and the page disagree: re-run `place_panel_text` for that panel instead of nudging the box back and forth |
| `the art leaves only N% of clear air above the highest head` | the drawing, not the lettering, is short of room: ask for the frame to be slid (`frame_win_pct`) or the panel re-cut from its `fallback_px` square. `headroom_pct` is the number to argue with |
| `type set X -> Y pt` | working as designed - reading type has one house size, which is a ceiling |
| `reaches ... outside the panel` | an SFX has no inset to protect it, so the outer letters really are cut by the frame: pull `center_pct` / `start_pct` a few percent inward |
| `is not an object` / `has no rect_pct` | the element was saved as a string - rewrite it as one JSON object, or let `place_panel_text` write it |
| tail aims at the wrong speaker | the panel's `speaker`/`face_boxes` do not agree with the drawing: fix `speaker` or `side`, do not drag `tail_tip_pct` across the frame |
| the same verdict twice on one panel | do not nudge again - the render prints a numbered ladder of what has not been tried (`lettering_tries` keeps the score). Work down it |
| `missing image` | the panel was never promoted - tell the director, do not fix art yourself |
| `% of the drawing lies outside the window` | the artwork's ratio is wrong for that panel - tell the director to redraw at `recommended_px`; your lettering is unaffected |

Everything below the verdict line prints whether or not the panel is clean, so read the notes as advice about *composition*, not as a pass/fail gate. Stop when there are no verdicts and the preview reads cleanly top-to-bottom, left-to-right.

## 8. Do Not

- Do not reword, re-case, or re-break an author's line; report a line you cannot fit instead.
- Do not rewrite the manifest file; every change is one `edit_manifest` call so the diff stays readable.
- Do not place text before the panel art exists as `_final.jpg` - coordinates would be guesses.
- Do not ship a wordless page; `render_comic_page` refuses one, and that refusal is a bug in your work, not the page.

## 9. Write Down What You Learned

Every panel and page report carries a `WHAT EARLIER RUNS LEARNED` block - the moves earlier letterers
paid renders for, printed on the report of the calls they apply to. A tight close-up, a two-hander and a
splash page get different lists, because what they need to know is different. Take the move that is
already there instead of buying it again with three renders.

When you buy one yourself, write it down with `note_discovery` before your final answer. Two sentences:
what is true about this kind of panel, and the move that follows from it. The class of thing worth
writing is exactly the kind that reads obvious afterwards - an upward bubble on a head that fills the
frame always drags its tail down the face, so `direction: "below"` is the fix and a tip nudge never is.

- `role` is `letterer`. Tag the situation the note applies to, not the mood: `bubble`, `tail`, `face`,
  `tight`, `closeup`, `two_hander`, `caption`, `narrator`, `sfx`, `diamond`, `overflow`, `grid`,
  `coordinates`, `page`, `assembly`.
- Write `situation` the way you met it ("head fills the top two thirds, bubble wanted the air above"),
  because that is what makes a note usable a month from now.
- Not for what `LAYOUT NOTES` already tells you, and not for one panel's coordinates - those live in the
  manifest as `rect_pct` and `tail_tip_pct`, which is the reviewable place for them.
- Never paste a long finding into your final answer instead. Long answers get truncated on the way out;
  the store is the one place the next agent is guaranteed to see it.
