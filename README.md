# comic_creator

A comic book pipeline: [FLUX.2 Klein 4B](https://github.com/modelscope/DiffSynth-Studio) draws the
panels, PyMuPDF letters them as vectors, and [smolagents](https://huggingface.co/docs/smolagents)
runs the issue one page at a time.

**Everything is data, not code.** What the director, the illustrator and the letterer decided - the
page goal, the grid, each panel's beat, who is on screen, the dialogue, where every bubble sits and
which way its tail points - all of it lives in `comic_manifest.json`, and the tools enforce and
report on it. You review a comic by reading one JSON file and editing one value, never by reading
Python.

## How a page gets made

```
story.md → page_layout → illustrator → letterer → pages/page_NN.pdf → comic_issue_01.pdf
           (grid, beats,   (refs/ sheets,     (elements,          (merge_comic_pdf)
            dialogue)       panel art)         vector type)
```

Each role is one agent with one skill file, and each page is its own conversation briefed from the
manifest - so a 40-page book never overflows anyone's context, and restarting a half-finished issue
costs only the unfinished pages.

## Layout

| Path | What it is |
| --- | --- |
| `comic_orchestrator.py` | the agents and the driver loop: one conversation per page, in page order |
| `tools/` | every capability an agent calls: layout planning, panel and page rendering, the bubble placement planner, manifest editing, page briefs, PDF merge, the discovery store |
| `skills/` | what each role is told to do, including the house numbers the tools enforce |
| `diffsynth-media-generator/server.py` | launcher for the local image model |
| `utils/` | the model clients |
| `_quality.py` | 233 checks over all of it |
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
run resumes from the `comic_manifest.json` inside it.

## License

BSD 2-Clause - see [LICENSE](LICENSE).
