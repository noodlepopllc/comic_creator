# comic_creator

A comic book pipeline: the image model draws the panels **with their lettering in them**, PyMuPDF
assembles them onto the page, and [smolagents](https://huggingface.co/docs/smolagents) runs the issue
one page at a time.

**Everything is data, not code.** What the director, the page layout and the illustrator decided - the
page goal, the grid, each panel's beat, who is on screen, the dialogue the panel is told to draw - all
of it lives in `comic_manifest.json`, and the tools enforce and report on it. You review a comic by
reading one JSON file and editing one value, never by reading Python.

## How a page gets made

```
story.md → page_layout → illustrator → pages/page_NN.pdf → comic_issue_01.pdf
           (grid, beats,   (refs/ sheets,    (assemble panels        (merge_comic_pdf)
            dialogue)       lettered art)     onto the paper)
```

Each role is one agent with one skill file, and each page is its own conversation briefed from the
manifest - so a 40-page book never overflows anyone's context, and restarting a half-finished issue
costs only the unfinished pages.

## Layout

| Path | What it is |
| --- | --- |
| `comic_orchestrator.py` | the agents and the driver loop: one conversation per page, in page order |
| `tools/` | every capability an agent calls: layout planning, panel and page rendering, the bubble placement planner, manifest editing, page briefs, PDF merge, the discovery store, and the folder a panel fix works in |
| `skills/` | what each role is told to do, including the house numbers the tools enforce |
| `diffsynth-media-generator/server.py` | launcher for the local image model |
| `utils/` | the model clients |
| `_quality.py` | 240 checks over all of it |
| `AGENTS.md`, `comic_rules.txt` | the rules the pipeline is held to |

An issue's own folder - `pages/`, `refs/`, the panel JPEGs, the page PDFs, `comic_manifest.json` -
is generated and not checked in.

## Running it

```bash
uv sync                                          # Python 3.12 exactly
python diffsynth-media-generator/server.py       # serves the weights in ./models
python comic_orchestrator.py                     # the book, skipping pages already on disk
python comic_orchestrator.py 3-6                 # or name the pages to work
python comic_orchestrator.py --issue my-story    # name the folder a new issue gets
python _quality.py                               # ALL PASS when the pipeline is healthy
```

The first run writes its own issue folder next to the code - one per story and date - and every later
run resumes from the `comic_manifest.json` inside it. [docs/manual.md](docs/manual.md) is the how-to:
every command, where each file lives, how to read a report, and what to do when something goes wrong.

### Fixing one panel you looked at

Measurement catches a clipped face and a wrong word. It does not catch a body with two right arms, and
that is the kind of thing a person notices first. So one panel can be repaired on its own:

```bash
cd issue_2026-12-28
python ../comic_orchestrator.py --page 2 --panel 4 \
       --note "she has two right arms, and a bit of her left arm shows as she shakes hands"
```

The issue folder is copied to `issue_2026-12-28_fix1` and the fix happens there - the drawn issue is
opened once, to be copied, and never written to. Inside the copy the director looks at the panel, hands
the note to the illustrator (one edit pass if the mistake is local, a fresh take if the body itself is
wrong), and re-renders that panel, that page and the merged PDF. Run the same command again for a second
attempt: it copies from the original again, so an attempt that goes badly costs a folder and nothing
else. `--dry-run` shows the copy it would make and the brief it would hand over, and writes nothing.

## Local history and publishing

Work is tracked locally in [Fossil](https://fossil-scm.org) and published to git in squash commits.
Fossil holds the granular history and the ticket board; this repository stays a clean line of
"features added, bugs fixed" commits, so nothing here needs a branch per experiment.

```bash
fossil/fossil.exe status                                  # what changed
fossil/fossil.exe ci -m "planner: stop bubbles overlapping faces"
fossil/fossil.exe ticket show "Open by stage"             # the board
powershell -File fossil/kit/publish.ps1 -Draft           # what would go out, from fossil history
powershell -File fossil/kit/publish.ps1 -Message "Lettering: numeric bubble planner"
```

`publish.ps1` checks that nothing non-text is being committed, squashes the working tree into one
commit, pushes it, and moves a fossil tag `published` so the next `-Draft` is exactly the delta
since the last publish. The `fossil/` folder itself is not checked in: it carries the binary, the
local database, and `fossil/kit/` - the setup script, the checks and the notes that make the same
workflow available in a new project by copying the folder.

## License

BSD 2-Clause - see [LICENSE](LICENSE).
