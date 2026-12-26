---
name: comic-pdf-builder
description: Plan story-driven comic pages and the cover as pure data in comic_manifest.json with `plan_comic_page`, render vector lettering and full-bleed covers with PyMuPDF, and refine by inspecting preview PNGs and nudging numbers.
---

# Comic PDF Builder Skill

Everything in a comic issue is data. `comic_manifest.json` holds the style bible, character sheets, page goals, panel rectangles, dialogue and every lettering coordinate. The tools only draw that data. To change an outcome, edit the manifest and re-render — never write a helper script.

## 1. Story-Driven Page Planning (`plan_comic_page`)

Never choose a `grid_matrix` at random. Define the page's dramatic arc (`page_goal`) and every panel's `panel_plans` first so panel shapes serve the story:

- `"establishing"` or `"slapstick_wide"`: Requires landscape width (`box_w > box_h`), such as `[1, 1, 1]` as a full row.
- `"vertical_reveal"`: Requires portrait height (`box_h > box_w`), spanning multiple rows.
- `"dialogue_closeup"` or `"action_beat"`: Works well in single split cells when dialogue is `"none"` or `"light"`.
- `"climax_splash"`: Requires at least 2 grid cells for dramatic payoff and heavier dialogue.
- `"cover_splash"`: The single cell of a `full_bleed=True` page 0 (the issue cover).
- Any panel with `"dialogue_load": "heavy"` (2 to 3 bubbles) must span at least 2 grid cells so bubbles do not crowd the characters.

### Example `plan_comic_page` Call

Write each beat as one `"beat_type | story_beat | dialogue_load"` string. This is the whole payload:

```python
plan_comic_page(
    page_num=1,
    grid_matrix=[[1, 1, 1], [2, 3, 3], [4, 4, 4]],
    page_goal="Introduce <the cast> in <the setting>, ending with <the decision that starts the book>.",
    panel_plans=[
        "establishing | Wide <the story's setting>; <CHAR_01> and <CHAR_02> notice <CHAR_03> at the front of the room. | light",
        "dialogue_closeup | Close-up: <CHAR_01> whispers to <CHAR_02>, both starstruck. | light",
        "action_beat | Wide slapstick action: <CHAR_03> backs into a stray cat and topples the rolling chalkboard as both girls gasp. | light",
        "slapstick_wide | Golden-hour wide shot from behind: the trio walks single-file down a forest trail, <CHAR_03> waving a letter excitedly. | heavy",
    ],
)
```

A dict keyed by panel ID works too, and the long `{beat_type, story_beat, dialogue_load}` form still parses. The list maps onto panel IDs in ascending order, so it must match the panel count in `grid_matrix`.

Always inspect `pages/page_XX_wireframe.png` via `inspect_image` after calling `plan_comic_page` to verify the beat pacing before generating art.

## 2. Externalized Manifest Schema (`comic_manifest.json`)

Every key has exactly one author, which is what lets three agents work without colliding: `page_layout` writes `page_goal`, `grid_matrix`, beats and `lines`; `illustrator` writes image files (and nothing here); `letterer` writes `elements` and `page_elements`; the director writes the top-level metadata. Geometry (`pdf_rect`, `recommended_px`) and file paths are derived by `plan_comic_page` - never hand-edit them.

Four keys exist so a page can be worked in its own conversation and the book can be checked without
reading it end to end:

| Key | Author | What it is |
| --- | --- | --- |
| `page_count` | director, at setup | How many interior pages the issue has. It is what lets the driver work one page per conversation instead of one conversation per issue. |
| `page_map` | director, at setup | `{"1": "what happens on page 1", ...}` - one line per page, in reading order. This is what a page's briefing is built from, so an unmapped page gets a briefing that says nothing. |
| `pages.N.recap` | director, after the page | Optional. Two or three sentences about what happened on a page, for the NEXT page's briefing. Leave it empty and the recap is derived from the beats, lines, cast and debts, which is right most of the time. Write it when something matters that no field holds. |
| `pages.N.panels.K.extra_figures` | illustrator | Only when a panel legitimately contains more bodies than its `cast` - `"two guards at the door"`, `"bodies on the steps"`. The figure count compares heads against `cast`, and a crowd is the one case where more people is correct. |

After planning and lettering, each page entry has this structure. **Only the shape is an example** - the title, the style and every trait come out of `story.md`, never out of this file. A title or a look copied from documentation is the one mistake that makes a book look like somebody else's:

```json
{
  "title": "<Title From Story.md> — Issue 01",
  "style_bible": "<the story's own style line, then era, linework, shading, faces, palette>, full bleed edge to edge artwork, no white border, no comic frame, no text, no speech bubbles, no words, no letters, no watermark",
  "characters": {
    "CHAR_01": {
      "name": "<name from story.md>",
      "ref_image": "refs/char_01.jpg",
      "prompt_traits": "<age, build, face, hair colour and style, signature outfit with its colours, expression - all from story.md>"
    }
  },
  "pages": {
    "1": {
      "page_goal": "<what this page establishes or turns>",
      "grid_matrix": [[1, 1, 1], [2, 3, 3], [4, 4, 4]],
      "wireframe": "pages/page_01_wireframe.png",
      "page_elements": [
        {
          "style": "plain_text",
          "text": "PAGE 1",
          "rect_pct": [44, 97.2, 56, 99.6],
          "font_size": 6.0,
          "text_color": [1.0, 1.0, 1.0]
        }
      ],
      "panels": {
        "1": {
          "beat_type": "establishing",
          "story_beat": "Wide shot of <the setting>; <CHAR_01> and <CHAR_02> notice <CHAR_03>.",
          "dialogue_load": "light",
          "pdf_rect": [24.0, 24.0, 453.0, 246.0],
          "frame_px": [928, 480],
          "recommended_px": [1296, 672],
          "border": true,
          "raw_image": "pages/page_01_panel_01_raw.jpg",
          "final_image": "pages/page_01_panel_01_final.jpg",
          "grid_image": "pages/page_01_panel_01_grid.png",
          "cast": ["CHAR_01", "CHAR_02"],
          "face_boxes": [[34, 8, 62, 42]],
          "qc_flags": ["extra arm on the right figure"],
          "lettering_frac": 0.21,
          "dialogue_need": 0.24,
          "lines": [
            { "speaker": "CHAR_01", "kind": "narrator", "text": "ATOMIC STATE COLLEGE" },
            { "speaker": "CHAR_01", "kind": "speech", "text": "<CHAR_03> is so dreamy!" },
            { "speaker": "CHAR_02", "kind": "speech", "text": "His bowtie is perfect!" }
          ],
          "elements": [
            {
              "style": "caption",
              "text": "ATOMIC STATE COLLEGE",
              "rect_pct": [2, 84, 30, 96],
              "font_size": 8.0
            },
            {
              "style": "speech",
              "text": "<CHAR_03> is so dreamy!",
              "rect_pct": [3, 2, 32, 18],
              "tail_tip_pct": [22, 39],
              "font_size": 8.5
            },
            {
              "style": "speech",
              "text": "His bowtie is perfect!",
              "rect_pct": [65, 2, 97, 18],
              "tail_tip_pct": [73, 42],
              "side": "right",
              "font_size": 8.5
            }
          ]
        }
      }
    }
  }
}
```

## 3. Supported Lettering Styles (`elements` and `page_elements`)

Items in `panels.<id>.elements` use `0..100%` coordinates relative to that panel's width and height. Items in `page_elements` use `0..100%` coordinates relative to the full page (headers, footers, titles, gutter-bridging boxes, cover type):

Written `lines` become `elements` by keeping `text` byte-identical and mapping `kind` to a style: `speech`→`speech`, `thought`→`thought`, `whisper`→`whisper`, `shout`→`shout`, `sfx`→`sfx`, `narrator`→`caption`. The lettering agent adds only the placement keys (`rect_pct`, `tail_tip_pct`, `font_size`).

- `"speech"`: White oval with solid black stroke and pointed tail (`tail_tip_pct: [tx%, ty%]`).
- `"thought"`: White oval with trailing shrinking thought circles aimed at `tail_tip_pct`.
- `"whisper"`: Dashed oval and dashed tail for hushed dialogue or radio comms.
- `"shout"`: Jagged starburst polygon for yelling, alarms, or dramatic exclamations.
- `"caption"`: Tinted rectangular narrative box (`fill` defaults to `[1.0, 0.96, 0.75]`). With `"text": ""` it paints only its rectangle, which is how scrims are done.
- `"sfx"`: Borderless sound effect text supporting `text_color`, `outline_color` (for contrast over dark art), and `rotate` (`0`, `90`, `180`, `270`).
- `"plain_text"`: Borderless floating text for page numbers, mastheads, credits, or diegetic signs.

Any element also accepts these optional keys:

- `"align"`: `"left"`, `"center"` or `"right"`, overriding the style's default alignment.
- `"fill_opacity"`: `0..1` transparency for the bubble/caption rectangle (cover scrims).
- `"outline_color"`: `[r,g,b]` halo behind the glyphs on any text style; pair with `"outline_width"` (default `1.2`, use `2`–`3` for a masthead).
- `"font"` / `"font_path"`: a different face for this one element (bold `comicbd.ttf` for cover titles). Silently ignored if the TTF is missing.
- `"role"`: an optional label (`title`, `tagline`, `badge`, `credits`) so intent survives the next edit round.

> **Layout is derived, not authored.** Give a bubble `text` + `tail_tip_pct` (+ `direction`), a caption `text` + `corner`, an `sfx` `text` + `center_pct` (or `start_pct`/`path_end_pct`). The shape is then sized from its own words - the renderer tries several line breaks at the requested size and keeps the tidiest box that fits, so a short line gets a small bubble instead of claiming the whole budget - and is nudged clear of the bubbles already drawn and of every `face_boxes` rectangle. `font_size` is a ceiling: a shape never covers more than ~62% x 42% of its panel, so the type steps down (to 7 pt at the worst) before the bubble is allowed to grow - small bubbles are the goal, and the chosen size comes back as `used_font_size`. `rect_pct` remains a manual override; words are packed into it, and if they still cannot fit the box is grown and reported. Nothing is ever dropped. `placed_pct` comes back written into the element: read-only.
>
> **Why it has to be derived:** a MuPDF textbox needs `font_size x 1.685` for its first line plus `font_size x 1.394` per extra line, and prints *nothing at all* if it gets less - not a partial render. Text areas are inset from the shape (speech/whisper 12%, thought 16%, shout 22% x 24%), which is why a box is never the same size as its type. `render_comic_page` reports what it decided as `LAYOUT NOTES`.
>
> **Panel geometry keys:** `pdf_rect` is where the panel sits on the page and `frame_px` is that box in pixels. `recommended_px` is the canvas the illustrator renders: deliberately larger than `frame_px`, because the frame is a window cut out of the drawing and the margin is there to be cut. `fallback_px` is a square drawing of the same scene, for a panel the model keeps drawing the wrong shape. `work_px` is what the drawing came back at, `frame_win_pct` is where the frame sits inside it (`[x0, y0, x1, y1]` in percent - **the number to edit to slide the camera**), and `bleed_pct` is how far the drawing overhangs. `fit_anchor` (`"center"` by default, or `top`/`bottom`/`left`/`right`) and `fit` (`cover`/`contain`/`stretch`) steer that cut. `headroom_pct` comes back on each render: the clear band above the highest face, in percent of frame height - how much room the captions had. `face_boxes` are the panel's keep-out rectangles, **in percent of the drawing**: a face outranks a neighbour, so a shape takes a slot that leaves every face readable even when that means bleeding past the frame or brushing another bubble. Readable rather than untouched is the rule - about a third of a face box may sit behind a shape's body, and the tail never counts, because a tail ends at its speaker.
>
> **`qc_flags`** is the panel's list of open drawing problems - `["extra arm on the right figure"]`, `["hand with six fingers"]` - written by the illustrator's anatomy check (§ klein4b-prompting). `[]` means the picture was checked and is clean. Every flag still open is repeated in the render notes and listed again by `merge_comic_pdf`, so a bad limb follows the panel into the book instead of vanishing with the conversation that found it.
>
> **`baked_text`** is the panel's answer to the question nothing else can ask: is there lettering drawn INTO the art? `"clean"`, or what you can see (`"empty balloon at the left, gibberish at the right"`). A drawn-in balloon is the one drawing problem lettering cannot work around - the vector bubbles are placed over it and the reader sees both - so `copy_workspace_file` will not promote a panel that has not answered. Unlike `qc_flags`, this one is a gate, not a debt.
>
> **How much paper a panel is:** `print_in` is the panel's printed size in inches, and `word_budget` is how many words that much paper can hold (the 50-75 of comic_rules.txt §4 scaled by area - a third-page panel is not owed a full page's conversation). `speakers` counts the distinct voices the panel's `lines` give it. All three exist so a mismatch is settled at plan time: two people talking want roughly a third of the page, and a panel under ~6 in² is a reaction, an insert or one line. Every panel is drawn at its printed size times `PRINT_PPI` (220 by default), so a full-width panel gets a far bigger canvas than a small one instead of everyone getting the same 960 px.
>
> **Where a bubble goes.** It hugs its speaker's side of the frame - whichever side of the panel the `tail_tip_pct` is on, or `side: "left"|"right"` to say so outright - and it is never parked back above the bubble that came before it on that side, so the conversation walks down the page. A reply from the other side sits level with the line it answers: one row, read left to right. Keep a character on the same side for a scene and the geography of the argument stays readable.
>
> **The panel's two verdict keys.** `lettering_frac` is how much of the panel its speech bubbles actually cover, `dialogue_need` what the same words would need at the size they were written for; `plan_comic_page` writes `dialogue_need` before any art exists so an over-stuffed panel is caught while it is still cheap. Over **half** the panel in bubbles is two beats wearing one frame, so the panel gets a `split` request: `keep` / `move` (which lines stay and which need their own panel), `panels_needed`, and an `ask` in the writer's language. The page cannot be lettered into fixing that, and the `split` replaces any `redraw` on the panel. A `redraw` is the other verdict: the words would fit, but every arrangement either covers a face or hides a word, so the *drawing* is in the way. It carries `quiet_zones_pct` - the patches of frame the words need - and an `ask` for a second take at the same `recommended_px` with the figures moved out of those zones (§ klein4b-prompting). Both requests survive re-planning and are listed by `merge_comic_pdf`, and both clear themselves the moment a render passes.
>
> **House style:** lettering prints in Comic Sans (`comic.ttf`), uppercase by default - `"case": "as_written"` opts one element out - and `sfx`/`shout` use Comic Sans Bold (`comicbd.ttf`).

### Each Panel Is Its Own Page (that is where the clipping comes from)

`render_comic_page` composes every panel on its own tiny PDF page - artwork first, then its lettering - and places that page into the sheet with one `insert_pdf`. Four consequences worth knowing while you fix a page:

- **`pdf_rect` is the only lever that positions a panel.** Its art, bubbles, narrator boxes and tails all travel together when you change it: `edit_manifest("pages.1.panels.3.pdf_rect", "24, 300, 453, 640")` moves the finished panel without touching anything inside it. The border is stroked last so it covers the trimmed edge.
- **The frame clips, so a shape may hang over it - but only when it must.** A bubble is parked wholly on the panel whenever the panel has room; when every slot inside is taken it bleeds past the frame rather than overlap a neighbour or hide a face, and the render says so. Author a `rect_pct` past 100% when you want a bleed on purpose.
- **The cut lives in the panel page's CropBox, not in the pixels.** That page is the whole drawing with its crop set to the frame, so everything outside is still in the file: edit `frame_win_pct` and re-render to bring a different part of the same drawing into view. No image is produced and no seed is re-run - but the lettering does not move with the frame, so re-read `tail_tip_pct` off the panel's grid afterwards or the tails will point at the art's old position.
- **Only the words are held inside.** Every shape is slid the shortest distance that keeps its *text* off the clip, so type is never cut in half by a frame. If you authored a `rect_pct` whose words crossed the frame, the box is pulled back and the render says so.

### Custom PyMuPDF Hook (`custom_script_path`)

If a page needs bespoke vector graphics (curved tails, multi-bubble connectors, custom banners), write a small Python script defining `def draw_custom(page, page_data):` and pass its path via `render_comic_page(page_num, custom_script_path="pages/page_01_custom.py")`. Exhaust the data options first.

## 4. Coordinate Grid and VLM Refinement Loop

1. Run `overlay_bubble_grid("pages/page_XX_panel_YY_preview.png", "pages/page_XX_panel_YY_grid.png")` on every finished panel. The preview is exactly the frame, so the ruler it produces *is* the coordinate system the manifest wants. (If you only have the `_final.jpg`, pass the panel's `frame_win_pct` as the fourth argument, or the numbers you read will be percentages of the drawing and every tail will sit a little off the mouth.)
2. Call `inspect_image("pages/page_XX_panel_YY_grid.png", ...)` to read `x:0..100` and `y:0..100` percentage positions:
   - Aim `tail_tip_pct` (`[tx%, ty%]`) roughly `3%` to `5%` outside the speaker's mouth, and pick the `direction` whose side of the head has real negative space—never type over faces, eyes, or the focal action.
   - Keep dialogue concise (`5` to `18` words per bubble) so `font_size` stays readable (`8.5` to `10.0` pt).
   - Park a thought cloud or a floating SFX with `center_pct` instead.
3. Save `elements` into `comic_manifest.json` and call `render_comic_page(page_num)`.
   - Read `LAYOUT NOTES` and fix the composition they describe (`direction`, `max_chars`, the anchor point) rather than box corners, then re-render.
4. Call `inspect_image("pages/page_XX_preview.png", ...)` on the 150 DPI preview:
   - Verify no face occlusion, accurate tail direction, crisp SFX contrast, and natural top-to-bottom, left-to-right reading order.
   - Apply small `+/- 3%` to `8%` percentage nudges to `rect_pct` or `tail_tip_pct` and re-render until clean.
5. Plan and render the cover as page 0 (§5), then `merge_comic_pdf([0, 1, ...N])` once every page passes inspection.

## 5. Cover = Page 0 (there is no cover tool)

The cover is ordinary page data in `manifest["pages"]["0"]`: one full-bleed panel plus its type in `page_elements`, rendered by `render_comic_page(0)` into `pages/page_00.pdf`. Same 477 x 738 pt trim as the interior, same raw-to-final promotion, same preview-and-nudge loop, and `merge_comic_pdf([0, ...])` puts it first.

```python
plan_comic_page(
    page_num=0,
    grid_matrix=[[1]],
    page_goal="Sell issue 1: the whole cast silhouetted against <the thing the story is about>.",
    full_bleed=True,
    panel_plans={"1": {
        "beat_type": "cover_splash",
        "story_beat": "<CHAR_01> and <CHAR_02> flank <CHAR_03> at dusk, <the thing that glows> behind them, open sky across the top quarter.",
        "dialogue_load": "none",
    }},
)
```

`full_bleed=True` zeroes margins and gutters so panel 1 fills the trim, writes `"border": false` so no frame is drawn, and returns `recommended_px: [640, 960]`. Inspect `pages/page_00_wireframe.png` before asking for art, exactly like an interior page.

Then the type goes in that page's `page_elements`, as `0..100%` of the whole trim:

```json
"page_elements": [
  { "style": "caption", "text": "", "rect_pct": [0, 0, 100, 22],
    "fill": [0, 0, 0], "fill_opacity": 0.25 },

  { "style": "plain_text", "role": "title", "text": "ATOMIC\nHEARTTHROBS",
    "rect_pct": [5, 2, 95, 19], "align": "center", "font_size": 36,
    "font": "comicbd", "font_path": "C:\\Windows\\Fonts\\comicbd.ttf",
    "text_color": [1, 1, 1], "outline_color": [0, 0, 0], "outline_width": 2.5 },

  { "style": "plain_text", "role": "tagline", "text": "LOVE IS A RADIOACTIVE LIE!",
    "rect_pct": [15, 19.5, 85, 24], "align": "center", "font_size": 11,
    "text_color": [1, 0.86, 0.3], "outline_color": [0, 0, 0] },

  { "style": "caption", "role": "badge", "text": "ISSUE 1\n$3.99\nJAN",
    "rect_pct": [5, 84, 22, 94], "align": "center", "font_size": 8,
    "fill": [1, 1, 1] },

  { "style": "plain_text", "role": "credits", "text": "Story & art • Issue 01",
    "rect_pct": [40, 95, 95, 98], "align": "right", "font_size": 7.5,
    "text_color": [1, 1, 1], "outline_color": [0, 0, 0] }
]
```

Every box above was measured against this trim, so the first render is clean and you only nudge from here. Zones that read well on 477 x 738 pt:

| Zone | `%` of trim `[x0, y0, x1, y1]` | Fits up to | Notes |
| --- | --- | --- | --- |
| masthead | `[5, 2, 95, 19]` | 40 pt | Title in bold `comicbd`; stack words with `\n` rather than shrinking one line |
| tagline | `[15, 19.5, 85, 24]` | 12 pt | One gold hook line |
| hero | `[5, 25, 95, 82]` | — | Art only — keep type off the faces |
| badge | `[5, 84, 22, 94]` | 8.5 pt | White `caption` box: issue no. / price / month |
| credits | `[40, 95, 95, 98]` | 8 pt | Right-aligned strip on the bottom edge |

- A `caption` with `"text": ""` paints only its rectangle, so legibility over busy art is solved with a scrim (`fill_opacity` `0.2`→`0.35`) and/or `outline_color` — data, not code.
- Cover art is generated like any panel: `pages/page_00_panel_01_raw` → `inspect_image` → `copy_workspace_file` to `pages/page_00_panel_01_final.jpg`. Ask for `images="<approved interior panel>, refs/char_01.jpg, ..."` so the cover matches the book, and keep the top ~20% as open sky.
- Iterate on `pages/page_00_preview.png` just like interior pages; the only cover-specific judgement is whether the type competes with the art.

## 6. What To Edit When Something Looks Wrong

| Symptom | Edit in `comic_manifest.json` |
| --- | --- |
| `shrunk ... to N pt` in `LAYOUT NOTES` | give the words room: `edit_manifest("...elements.0.max_chars", "30")` or flip `edit_manifest("...elements.0.direction", "below")` |
| type hard to read over art | append a scrim caption: `edit_manifest("pages.0.page_elements.-", '{"style":"caption","text":"","rect_pct":[0,0,100,22],"fill":[0,0,0],"fill_opacity":0.3}')`, or add `outline_color` / `outline_width` to the text |
| bubble covers a face | `edit_manifest("pages.1.panels.2.elements.0.direction", "below")`, or move its `tail_tip_pct` 3–8% so the bubble lands in negative space |
| tail points at the wrong speaker | `edit_manifest("pages.1.panels.2.elements.0.tail_tip_pct", "48, 44")` (`3`–`5%` outside that mouth) |
| wrong words in a bubble | `edit_manifest("pages.1.panels.2.elements.0.text", "NEW TEXT\\nHERE")` |
| unwanted black frame on a full-bleed page | `edit_manifest("pages.0.panels.1.border", "true")` (or `false`) |
| `missing image` warning in the render log | the `_final.jpg` was never promoted — run `copy_workspace_file` |
| a character is on screen who should not be | the panel's `cast` handed the illustrator an extra sheet: `edit_manifest("pages.1.panels.2.cast", "CHAR_01")`, then have the illustrator redraw that panel with only that reference |
| `N% of the drawing lies outside the window` | the drawing is not the shape the frame is: redraw at the panel's `recommended_px` with the composition inside the middle 80%. If the model will not hold that shape, draw it at `fallback_px` (a square) and cut the band with `frame_win_pct`. `"fit":"contain"` letterboxes the whole drawing instead - a last resort, and the panel is never stretched |
| `that is the orientation, not a size problem` | width and height were swapped when the panel was drawn: redraw at `recommended_px` with the axes the right way round |
| heads or a face look cut off at the top of a panel | the window is sitting too low in the drawing: raise it by editing `frame_win_pct` (smaller `y0`/`y1`), then re-render. `edit_manifest("pages.1.panels.2.fit_anchor", "top")` does the same thing for a panel that has no `frame_win_pct` yet |
| `'...' covers N% of the face` / `sfx '...' covers N% of a face` | a shape is over about a third of a `face_boxes` rectangle, so the face is hidden rather than grazed - and a graze is fine, as is a tail ending at the mouth: move its `tail_tip_pct`/`center_pct` (or `start_pct` for an `sfx`) into the clear space, or split the line into two bubbles |
| `'...' shares the panel edge with a neighbour` | the panel is too full: the renderer chose a face-free slot even though it touches a neighbour, so fix the words - split the line across two bubbles, or shorten it - rather than accepting two bubbles glued together |
| `speech bubbles take up N% of the panel` (over 50%) | the panel has a `split`: it is two beats wearing one frame. Keep its `keep` lines, give its `move` lines a panel of their own (`panels_needed` says how many), re-plan the page, and re-letter both. Do not fix this by shrinking type |
| `the drawing is what is in the way` | the panel has a `redraw`: hand it to the illustrator for a second take at the same `recommended_px`, figures moved out of `quiet_zones_pct`. Redrawing is cheaper than re-cutting the page and the request clears itself |
| `readable, but the art is mostly a page for words` (33-50%) | no request yet, but the panel is carrying a lot: cut a line, or move the second half of the exchange into the next panel before it turns into a `split` |
| an extra arm, a hand with the wrong number of fingers, a doubled face | a drawing problem, so it goes to the illustrator, never into the lettering: the panel keeps a `qc_flags` entry naming it until the art is fixed. Spend one `edit_image` pass on exactly that limb, or redraw at `recommended_px` if there are two flags |
| a bubble is cut off by the panel edge | the frame clipping is intentional: the shape may hang over, its words never do. Act only when it looks wrong - `'...' had no room left on the panel, so it bleeds past the frame` means the panel is genuinely full, so shorten the line, split it across two bubbles, or move a `tail_tip_pct` |
| a whole panel needs to move | `edit_manifest("pages.1.panels.2.pdf_rect", "24, 300, 453, 640")` - art, lettering and tails all move with it, because the panel is composed as one page and placed at that rectangle |
| `this drawing has N px of canvas outside the frame` | slide the window before asking for art: `edit_manifest("pages.1.panels.2.frame_win_pct", "8.5, 20.0, 91.4, 100.0")` picks a different part of the same drawing, keeps the frame's exact proportions, and re-letters with no re-draw |
| `the art leaves only N% of clear air above the highest head` | the panel is letterable only where the drawing has air. `headroom_pct` is what the art gave you; either slide `frame_win_pct` into the part of the drawing that has it, or re-render the panel at `fallback_px` and cut the band through the faces |
| a thin panel (wider than ~2:1) has no room for words at all | a thin frame drawn thin is a letterbox the model fills edge to edge. Re-render the panel at its `fallback_px` (a square of the same scene) and set `frame_win_pct` so the frame is the band the panel's ratio calls for - the frame comes out the planned size either way |
| `this panel has been rendered N times and still reads redraw` | the renderer is keeping score in `lettering_tries` and is telling you the loop is not making progress. Work down the numbered ladder it prints - slide, then free the shape's `rect_pct`, then `fallback_px`, then cut a line, then split - and do not re-render with one bubble nudged 2% |

None of these need a code change: render, look at the PNG, edit the numbers in the manifest, render again. Use `edit_manifest` for every one of those edits (see §7) so you only ever touch the one value that is wrong.

## 7. Editing One Node At A Time (`show_manifest`, `edit_manifest`)

The manifest is the project's memory, and it grows with the issue. Never read all of it and never rewrite it after creating it once — read a subtree, change one value, re-render, look. That is what keeps a 5-page issue and a 50-page issue equally cheap to work on.

```python
show_manifest("")                                  # shape of the file, not its contents
show_manifest("pages.7")                           # one page
show_manifest("pages.7.panels.2.elements.0")        # one bubble

edit_manifest("pages.7.page_goal", "<the turn this page turns>")
edit_manifest("pages.7.panels.2.story_beat", "Close-up: <CHAR_01>, jaw set, glaring up.")
edit_manifest("pages.7.panels.2.elements.0.font_size", "8.5")
edit_manifest("pages.7.panels.2.elements.0.direction", "below")               # re-place, don't re-box
edit_manifest("pages.7.panels.2.elements.0.tail_tip_pct", "48, 44")           # bare numbers -> list
edit_manifest("pages.7.panels.2.elements.-", '{"style":"speech","text":"Free me now.","tail_tip_pct":[48,40],"direction":"above-right","font_size":8.5}')
edit_manifest("pages.7.panels.2.elements.1", delete=True)
```

- Paths are dot separated. Dict keys are written as they appear (`pages.7.panels.2`), list entries by position (`elements.0`), and a trailing `.-` appends to a list.
- `value` is JSON when it parses (`"8.5"` is a number, `"heavy"` is a string, `"[50,2,96,20]"` or `50, 2, 96, 20` is a list of numbers), otherwise the raw string.
- Every edit prints `path: old -> new` and which `render_comic_page` to re-run. Edits that would invent a page or panel you never planned are refused — call `plan_comic_page` instead of guessing at geometry.
- One call per change is the point: it keeps each step reviewable, and the printout is the change log.
