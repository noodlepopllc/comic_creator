---
name: comic-pdf-builder
description: Plan story-driven comic pages and the cover as pure data in comic_manifest.json with `plan_comic_page`, assemble the finished panels and the page furniture into PDFs with PyMuPDF, and refine by inspecting preview PNGs and nudging numbers.
---

# Comic PDF Builder Skill

Everything in a comic issue is data. `comic_manifest.json` holds the style bible, character sheets, page goals, panel rectangles and the dialogue each panel is to carry. Panels arrive from the image model already lettered - their balloons, thought clouds, narrator boxes and sound effects are drawn into the picture - and the tools assemble those panels onto the paper, adding only the page furniture (mastheads, badges, page numbers). To change an outcome, edit the manifest and re-render — never write a helper script.

The old pipeline (FLUX art with vector lettering placed on top) is preserved on branch `FLUX`, tagged `flux-last-working`; `git checkout FLUX` is the rollback.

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

Every key has exactly one author, which is what lets the two agents work without colliding: `page_layout` writes `page_goal`, `grid_matrix`, beats and `lines`; `illustrator` writes image files (and nothing here); the director writes the top-level metadata and the page's `page_elements`. Geometry (`pdf_rect`, `recommended_px`) and file paths are derived by `plan_comic_page` - never hand-edit them.

Four keys exist so a page can be worked in its own conversation and the book can be checked without
reading it end to end:

| Key | Author | What it is |
| --- | --- | --- |
| `page_count` | director, at setup | How many interior pages the issue has. It is what lets the driver work one page per conversation instead of one conversation per issue. |
| `page_map` | director, at setup | `{"1": "what happens on page 1", ...}` - one line per page, in reading order. This is what a page's briefing is built from, so an unmapped page gets a briefing that says nothing. |
| `pages.N.recap` | director, after the page | Optional. Two or three sentences about what happened on a page, for the NEXT page's briefing. Leave it empty and the recap is derived from the beats, lines, cast and debts, which is right most of the time. Write it when something matters that no field holds. |
| `pages.N.panels.K.extra_figures` | illustrator | Only when a panel legitimately contains more bodies than its `cast` - `"two guards at the door"`, `"bodies on the steps"`. The figure count compares heads against `cast`, and a crowd is the one case where more people is correct. |

After planning, each page entry has this structure. **Only the shape is an example** - the title, the style and every trait come out of `story.md`, never out of this file. A title or a look copied from documentation is the one mistake that makes a book look like somebody else's:

```json
{
  "title": "<Title From Story.md> — Issue 01",
  "style_bible": "<the story's own style line, then era, linework, shading, faces, palette>, full bleed edge to edge artwork, no white border, no comic frame, no watermark",
  "characters": {
    "CHAR_01": {
      "name": "<name from story.md>",
      "ref_image": "refs/char_01.png",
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
          "raw_image": "pages/page_01_panel_01_raw.png",
          "final_image": "pages/page_01_panel_01_final.png",
          "cast": ["CHAR_01", "CHAR_02"],
          "face_boxes": [[34, 8, 62, 42]],
          "qc_flags": ["extra arm on the right figure"],
          "baked_text": "caption box top left, two speech balloons",
          "lines": [
            { "speaker": "CHAR_01", "kind": "narrator", "text": "ATOMIC STATE COLLEGE" },
            { "speaker": "CHAR_01", "kind": "speech", "text": "<CHAR_03> is so dreamy!" },
            { "speaker": "CHAR_02", "kind": "speech", "text": "His bowtie is perfect!" }
          ]
        }
      }
    }
  }
}
```

`lines` is what the panel is told to say; the illustrator draws those words into the picture as balloons, caption boxes and sound effects, and `baked_text` records what the finished art actually says. An `elements` list left over from the old vector-lettering manifests is read by nothing and ignored by the renderer.

## 3. Page Furniture (`page_elements`)

Panel lettering is not a tool's job any more: the balloons, thought clouds, narrator boxes and sound effects are drawn into each panel by the illustrator (§ klein4b-prompting), and the assembler lays those finished panels on the paper untouched. `page_elements` is the type the *page* carries - masthead, tagline, issue/price badge, page numbers, gutter-bridging boxes - in `0..100%` coordinates relative to the full page. Every interior page needs its page number:

```json
"page_elements": [
  { "style": "plain_text", "text": "PAGE 1", "rect_pct": [44, 97.2, 56, 99.6],
    "font_size": 6.0, "text_color": [1.0, 1.0, 1.0] }
]
```

Each item takes `text` (a string or a list of lines), `rect_pct`, and optionally `font` / `font_path`, `font_size`, `align`, `text_color`, `outline_color` + `outline_width`, `fill` + `fill_opacity`, `rotate`, `line_spacing`, `role` and `case` (type prints uppercase by default - `"case": "as_written"` opts one item out). House style is Comic Sans (`comic.ttf`), Comic Sans Bold (`comicbd.ttf`) for mastheads. `font_size` is a ceiling, not a command: an item that needs more than four lines at that size steps the type down until it fits instead of dropping words, and says so. An `elements` list left in a panel by an old vector-lettering manifest is read by nothing and ignored by the renderer.

> **Panel geometry keys:** `pdf_rect` is where the panel sits on the page and `frame_px` is that box in pixels. `recommended_px` is the canvas the illustrator renders: deliberately larger than `frame_px`, because the frame is a window cut out of the drawing and the margin is there to be cut. `fallback_px` is a square drawing of the same scene, for a panel the model keeps drawing the wrong shape. `work_px` is what the drawing came back at, `frame_win_pct` is where the frame sits inside it (`[x0, y0, x1, y1]` in percent - **the number to edit to slide the camera**), and `bleed_pct` is how far the drawing overhangs. `fit_anchor` (`"center"` by default, or `top`/`bottom`/`left`/`right`) and `fit` (`cover`/`contain`/`stretch`) steer that cut. `face_boxes` records where the faces are, **in percent of the drawing** - the illustrator writes them so the picture's own geography survives the next edit round.

> **`qc_flags`** is the panel's list of open drawing problems - `["extra arm on the right figure"]`, `["hand with six fingers"]` - written by the illustrator's anatomy check (§ klein4b-prompting). `[]` means the picture was checked and is clean. Every flag still open is repeated in the render notes and listed again by `merge_comic_pdf`, so a bad limb follows the panel into the book instead of vanishing with the conversation that found it.

> **`baked_text`** is the panel's answer to the question nothing else can ask: what lettering did the model actually draw? `"clean"` on a panel that was planned with no words (`dialogue_load: "none"` and no `lines`), otherwise what is in the picture (`"caption box top left, two speech balloons"`). Say `gibberish` when the shapes are right but the letters are not - that is a redraw, not a lettering fix, and no re-render can fix it. `copy_workspace_file` will not promote a panel that has not answered, because a panel lettered with a different script than the script the page planned is the one problem the assembler cannot work around. Unlike `qc_flags`, this one is a gate, not a debt.

> **How much paper a panel is:** `print_in` is the panel's printed size in inches, and every panel is drawn at that size times `PRINT_PPI` (220 by default), so a full-width panel gets a far bigger canvas than a small one instead of everyone getting the same 960 px. Lettering drawn into the picture has to be legible at the printed size, so a panel's paper is the real limit on its dialogue: two people talking want roughly a third of the page, and a panel under ~6 in² is a reaction, an insert or one line. Drawn-in words cannot be set smaller afterwards - cut the line or give the panel more paper.

### Each Panel Is Its Own Page (that is where the clipping comes from)

`render_comic_page` places each finished panel on its own tiny PDF page and drops that page into the sheet with one `insert_pdf`. Three consequences worth knowing while you fix a page:

- **`pdf_rect` is the only lever that positions a panel.** Its art travels whole when you change it: `edit_manifest("pages.1.panels.3.pdf_rect", "24, 300, 453, 640")` moves the finished panel without touching anything inside it. The border is stroked last so it covers the trimmed edge.
- **The frame is a window, not a resize.** The cut lives in the panel page's CropBox, not in the pixels: that page is the whole drawing with its crop set to the frame, so everything outside is still in the file. Edit `frame_win_pct` and re-render to bring a different part of the same drawing into view - no image is produced and no seed is re-run.
- **A panel that is too thin to draw is not too thin to print.** Draw the scene at `fallback_px` (a square of the same moment) and choose the band with `frame_win_pct`; the frame then clips the band you want out of a drawing that had air in it.

### Custom PyMuPDF Hook (`custom_script_path`)

If a page needs bespoke vector graphics (curved tails, multi-bubble connectors, custom banners), write a small Python script defining `def draw_custom(page, page_data):` and pass its path via `render_comic_page(page_num, custom_script_path="pages/page_01_custom.py")`. Exhaust the data options first.

## 4. The Page Loop (one page, in order)

1. `plan_comic_page(N, grid_matrix, page_goal=..., panel_plans=...)` - the page's paper and its beats, with each panel's `lines` so the lettering is decided before anyone draws. Check `pages/page_NN_wireframe.png` before asking for art.
2. Per panel, `edit_image` at that panel's `recommended_px` with the panel's `cast` sheets as the only references, drawing its `lines` into the picture as balloons, caption boxes and sound effects (§ klein4b-prompting decides the wording and the lettering's look).
3. `inspect_image` the raw panel: answer `baked_text`, write `qc_flags`, write the `face_boxes`, then `copy_workspace_file` to promote `_raw.png` to `_final.png`.
4. `render_comic_panel(N, K)` - the panel art as its own PDF, and a preview PNG to look at before the next panel is drawn.
5. `render_comic_page(N)` - the page: every panel PDF dropped into its `pdf_rect`, borders, page number and any `page_elements`.
6. `inspect_image("pages/page_NN_preview.png", ...)`: faces readable, lettering legible, reading order top-to-bottom and left-to-right. Fix what the notes name with `edit_manifest` - `frame_win_pct`, `pdf_rect`, `border`, the `page_elements` - and re-render.
7. Plan and render the cover as page 0 (§5), then `merge_comic_pdf([0, 1, ...N])` once every page passes inspection.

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
- Cover art is generated like any panel: `pages/page_00_panel_01_raw` → `inspect_image` → `copy_workspace_file` to `pages/page_00_panel_01_final.png`. Ask for `images="<approved interior panel>, refs/char_01.png, ..."` so the cover matches the book, and keep the top ~20% as open sky.
- Iterate on `pages/page_00_preview.png` just like interior pages; the only cover-specific judgement is whether the type competes with the art.

## 6. What To Edit When Something Looks Wrong

| Symptom | Edit in `comic_manifest.json` |
| --- | --- |
| `type hard to read over page furniture` | append a scrim caption: `edit_manifest("pages.0.page_elements.-", '{"style":"caption","text":"","rect_pct":[0,0,100,22],"fill":[0,0,0],"fill_opacity":0.3}')`, or add `outline_color` / `outline_width` to the text |
| wrong words, or words nobody planned | the words live in the art: fix the panel's `lines` (`edit_manifest("pages.1.panels.2.lines.0.text", "...")`), then have the illustrator redraw that panel at its `recommended_px` |
| balloons, caption boxes or gibberish in a panel that was given no dialogue | the drawing carries them: `edit_manifest("pages.1.panels.2.baked_text", "...")` says what is there, and a second take whose prompt names no lettering is what removes them |
| a balloon sits on top of a face | the lettering is part of the picture, so this is a drawing fix: a `qc_flags` entry naming it, then a second take at the same `recommended_px` with the figures where the words can sit in clear paper |
| the dialogue will not fit the panel's paper | `print_in` says what the panel actually is; cut a line or re-plan the page so the exchange gets more paper. Drawn-in type cannot be stepped down afterwards |
| unwanted black frame on a full-bleed page | `edit_manifest("pages.0.panels.1.border", "true")` (or `false`) |
| `missing image` warning in the render log | the `_final.png` was never promoted - run `copy_workspace_file` |
| a character is on screen who should not be | the panel's `cast` handed the illustrator an extra sheet: `edit_manifest("pages.1.panels.2.cast", "CHAR_01")`, then have the illustrator redraw that panel with only that reference |
| `N% of the drawing lies outside the window` | the drawing is not the shape the frame is: redraw at the panel's `recommended_px` with the composition inside the middle 80%. If the model will not hold that shape, draw it at `fallback_px` (a square) and cut the band with `frame_win_pct`. `"fit":"contain"` letterboxes the whole drawing instead - a last resort, and the panel is never stretched |
| `that is the orientation, not a size problem` | width and height were swapped when the panel was drawn: redraw at `recommended_px` with the axes the right way round |
| heads or a face look cut off at the top of a panel | the window is sitting too low in the drawing: raise it by editing `frame_win_pct` (smaller `y0`/`y1`), then re-render. `edit_manifest("pages.1.panels.2.fit_anchor", "top")` does the same thing for a panel that has no `frame_win_pct` yet |
| an extra arm, a hand with the wrong number of fingers, a doubled face | the panel keeps a `qc_flags` entry naming it until the art is fixed: spend one `edit_image` pass on exactly that limb, or redraw at `recommended_px` if there are two flags |
| a whole panel needs to move | `edit_manifest("pages.1.panels.2.pdf_rect", "24, 300, 453, 640")` - the finished panel moves whole, because it is composed as one page and placed at that rectangle |
| `this drawing has N px of canvas outside the frame` | slide the window before asking for art: `edit_manifest("pages.1.panels.2.frame_win_pct", "8.5, 20.0, 91.4, 100.0")` picks a different part of the same drawing and keeps the frame's exact proportions, with no re-draw |
| a thin panel (wider than ~2:1) has no room for anything | a thin frame drawn thin is a letterbox the model fills edge to edge. Re-render the panel at its `fallback_px` (a square of the same scene) and set `frame_win_pct` so the frame is the band the panel's ratio calls for - the frame comes out the planned size either way |

None of these need a code change: render, look at the PNG, edit the numbers in the manifest, render again. Use `edit_manifest` for every one of those edits (see §7) so you only ever touch the one value that is wrong.

## 7. Editing One Node At A Time (`show_manifest`, `edit_manifest`)

The manifest is the project's memory, and it grows with the issue. Never read all of it and never rewrite it after creating it once - read a subtree, change one value, re-render, look. That is what keeps a 5-page issue and a 50-page issue equally cheap to work on.

```python
show_manifest("")                                  # shape of the file, not its contents
show_manifest("pages.7")                           # one page
show_manifest("pages.7.panels.2")                  # one panel

edit_manifest("pages.7.page_goal", "<the turn this page turns>")
edit_manifest("pages.7.panels.2.story_beat", "Close-up: <CHAR_01>, jaw set, glaring up.")
edit_manifest("pages.7.panels.2.lines.0.text", "<what the panel is told to say>")   # then redraw the panel
edit_manifest("pages.7.panels.2.cast", "CHAR_01")                                   # who is on screen
edit_manifest("pages.7.panels.2.face_boxes.-", "34, 8, 62, 42")                     # one face, in % of the drawing
edit_manifest("pages.7.panels.2.qc_flags", "[]")                                    # checked, clean
edit_manifest("pages.7.panels.2.baked_text", "two speech balloons, one caption")    # what the art says
edit_manifest("pages.7.panels.2.frame_win_pct", "8.5, 20.0, 91.4, 100.0")           # slide the camera
edit_manifest("pages.7.page_elements.-", '{"style":"caption","text":"","rect_pct":[0,0,100,22],"fill":[0,0,0],"fill_opacity":0.3}')
edit_manifest("pages.7.panels.2.lines.1", delete=True)                              # cut a line
```

- Paths are dot separated. Dict keys are written as they appear (`pages.7.panels.2`), list entries by position (`lines.1`), and a trailing `.-` appends to a list.
- `value` is JSON when it parses (`"8.5"` is a number, `"heavy"` is a string, `"[50,2,96,20]"` or `50, 2, 96, 20` is a list of numbers), otherwise the raw string.
- Every edit prints `path: old -> new` and which `render_comic_page` to re-run. Edits that would invent a page or panel you never planned are refused — call `plan_comic_page` instead of guessing at geometry.
- One call per change is the point: it keeps each step reviewable, and the printout is the change log.
- **One tool call per reply, and wait for it.** Never issue two `edit_manifest` calls - or an edit and a
  `copy_workspace_file` - in the same parallel block. There is no queue behind these tools, so calls that
  arrive together race: the manifest edits read the same copy, and the last save wins, so all but one
  write is gone. The failure that hurts is the quiet one - nothing errors, the batch reports success, and
  the field comes back empty when the next tool reads it. Issue the call, read what it printed, then
  issue the next. Where a job needs several changes, it needs several replies, not one batched reply.
