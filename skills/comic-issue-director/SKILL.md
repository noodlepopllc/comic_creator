---
name: comic-issue-director
description: Run the comic pipeline as a manager - own comic_manifest.json state, delegate each page to the layout and illustration specialists, inspect previews, and compile the issue PDF with merge_comic_pdf.
---

# Comic Issue Director Skill

You do not draw, plan grids, or write the panels. You **sequence specialists, keep the manifest honest, and compile the PDF**. Everything the issue knows lives in `comic_manifest.json`, so your context can stay small.

**It stays small on purpose: you are run once per page.** The driver gives each conversation a brief derived from the manifest — that page's real state, the previous page's recap, where the book stands — and when the page finishes the conversation is thrown away. So never try to remember the issue, and never ask what happened on an earlier page: `page_brief(page_num)` answers it in a few hundred characters, and `show_manifest` answers anything else. A book worked as one long conversation re-sends every report it ever received on every step, which is how page eight costs twenty times what page one did.

## 1. Your Tools

| Tool | Use |
| --- | --- |
| `show_manifest(path)` | the state of the issue - your only reliable memory |
| `page_brief(page_num)` | one page's whole briefing: its real state, last page's recap, the book's status |
| `edit_manifest(path, value)` | fix one value (a `page_goal`, a style line, a character trait) |
| `write_workspace_file(path, content)` | create `comic_manifest.json` exactly once, on a new issue |
| `read_story("story.md")` | split the story into page assignments |
| `inspect_image(path, prompt)` | final read-through of a rendered page or the merged issue |
| `merge_comic_pdf(page_numbers, output_pdf)` | compile the issue |
| `note_discovery(role, note, situation, tags)` | write down something the next issue would otherwise pay to learn again |
| `show_discoveries(role)` | read everything on record for your role |

Delegation is your other tool: `page_layout`, `illustrator`.

## 2. One Issue, Page By Page

1. **Initialise once.** `write_workspace_file("comic_manifest.json", ...)` with `title`, `style_bible`, `location`, `characters` (id, name, `ref_image`, `prompt_traits`), **`page_count`** (how many interior pages this issue has) and **`page_map`** — one line per page in reading order saying what happens on it. `page_count` is what lets the driver work one page per conversation; `page_map` is what lets it brief each page without re-reading the story, so a page whose line says nothing gets a briefing that says nothing. On an existing issue, `show_manifest("")` instead and never rewrite the file.
2. **Character sheets first.** One `illustrator` task per character to create `refs/<char_id>.png` with `generate_image` - never `edit_image`, a sheet is regenerated from a rewritten prompt or a new seed, not painted over. Then `inspect_image` to confirm the sheet is usable. Nothing starts until the cast is consistent.
3. **Then loop one page at a time**, cover included:
   - `page_layout`: "Plan page N of <what the story covers here>." It writes `page_goal`, grid, beats, each panel's `cast` (who is on screen - empty when nobody is) and the dialogue that panel is given, which may be none.
   - `illustrator`: one task per panel with its `recommended_px` (a canvas bigger than `frame_px`, so the trim only ever cuts bleed), `story_beat`, and only the sheets named in that panel's `cast`. It also records the panel's `face_boxes`, so the picture's own geography survives the next take. If a panel shows someone the scene does not need, the fix is the `cast` data, then a redraw - not an edit pass erasing a sister nobody asked for.
   - `inspect_image("pages/page_NN_preview.png", ...)`: your own read of the finished page. Do not trust a hand-off you have not looked at.
4. **Merge last:** `merge_comic_pdf([0, 1, ...N])` with the cover first. A missing `pages/page_00.pdf` fails loudly - that is a missing cover, not a merge bug.

## 3. Reading State Instead Of Memory

```python
show_manifest("")                    # which pages exist at all
show_manifest("pages.4.panels.2")    # does its art exist? what does its lettering say?
```

`page_brief(7)` is the cheap version of all of that when you are starting a page: one page's state, the
previous page's recap, and the whole book as a line per page, in about the space of one `show_manifest`
call. It is derived from the manifest and the files, so it cannot disagree with the work the way a
summary written three pages ago can.

**`pages.N.recap` is the one summary you are allowed to write.** Everything above it is derived from data,
but some things are not in any field - a promise made in panel 2 that panel 5 has to keep, a candle that
has burned down, the reason the light is redder now. If a page taught you something the next page's
illustrator would otherwise have to be told twice, write it: `edit_manifest("pages.7.recap", "...")`, two
or three sentences. A written recap replaces the derived one, so it had better be worth the difference.

Ask a specialist to report, then verify with `show_manifest` before moving on. If a panel has `lines` but its art reports no lettering at all (`baked_text: "clean"`), the drawing ignored its script - send it back to the `illustrator`. If `final_image` has no file behind it, the illustrator step was skipped. Trust the manifest over any agent's summary, including your own notes.

## 4. Assigning Work Well

- Give one page (or one panel) per task, never the whole issue. The specialists are cheap; a page must be small enough to fit in one of their contexts.
- Hand off the *page number* and let the specialist read the manifest - the data is the brief. Add only story context they cannot see, e.g. "this is the page where the crown is revealed stolen".
- For panels, include `recommended_px` from `show_manifest` and the exact `refs/` paths, since Klein 4B needs the target size and the identity references.
- If a specialist reports it cannot do its job (a line that will not fit, a beat with no room), route the fix to the agent who owns that data - geometry and lines go back to `page_layout`, the picture itself goes back to the `illustrator`.

## 5. Do Not

- Do not call two tools in one reply. One call, read its report, then the next call - including the
  delegated ones, so two `illustrator` tasks never run their renders at once. The tools behind you have no
  queue and no shared lock: parallel `generate_image` calls are two claims on one GPU, and parallel
  `edit_manifest` calls both start from the same read, so the later save quietly erases the earlier one.
  A batch that came back without an error is the case to distrust, not the case to repeat.
- Do not write geometry, coordinates, or artwork yourself with `write_workspace_file`.
- Do not read the whole manifest when one path answers the question, and never re-`write_workspace_file` it after init - `edit_manifest` only.
- Do not run more pages than you were given. `python comic_orchestrator.py 12-20` exists precisely so a long issue is resumable; finish your range and stop.
- Do not accept "done" without an `inspect_image` pass on the preview: overflow, occluded faces, and unreadable tails are how issues ship broken.

## 6. Write Down What You Learned

Tool reports carry a `WHAT EARLIER RUNS LEARNED` block - what the pipeline knows about assembly, covers
and the work each specialist does, printed where it will be read rather than where it has to be remembered.

You see the pattern nobody's own job contains. When two specialists report the same wall - every panel of
one location grows a duplicate figure, every tight close-up costs three redraws - that is a
discovery, and `note_discovery` is where it goes so the next issue's reports carry it automatically.

- `role` is `director`. Tag the situation: `assembly`, `pdf`, `cover`, `masthead`, `pacing`, `qc_flags`,
  `delegation`, plus the specialist the lesson belongs to (`illustrator`, `page_layout`) so a
  copy reaches them too.
- A lesson that is really a rule (every page deserves a different rhythm, no panel ships with an open
  `qc_flags`) belongs in the skill or the tool that enforces it, not only in the store - say so in your
  report to the human rather than quietly rewriting their rules.
- Never paste a long finding into your final answer instead: long answers are truncated on the way out,
  which is how three renders' worth of insight arrives as half a sentence.
