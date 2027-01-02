import inspect
import json
import os
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

import mcp
from mcp import StdioServerParameters
from PIL import Image
from skills import SkillLibrary, build_agent
from smolagents import (
    ChatMessage,
    MessageRole,
    OpenAIServerModel,
    ToolCallingAgent,
    ToolCollection,
    tool,
)

from tools.discoveries import lessons_for_path, note_discovery, show_discoveries
from tools.fix_issue import copy_issue, fix_brief, fix_folder, pristine
from tools.merge_comic_pdf import merge_comic_pdf
from tools.manifest_edit import promotion_gate
from tools.manifest_edit import edit_manifest, show_manifest
from tools.page_brief import (compose_brief, page_brief, page_complete, page_order, page_status,
                              parse_pages)
from tools.plan_comic_page import plan_comic_page
from tools.render_comic_page import render_comic_page
from tools.render_comic_panel import render_comic_panel

# PROJECT is where the code lives: skills, utils, the model launcher. WORKSPACE is the issue being made
# - the folder this run writes story.md, comic_manifest.json, refs/, pages/ and the PDF into. Every tool
# takes paths relative to the current directory and every agent thinks in "pages/page_01_...", so the
# whole run is anchored by chdir'ing here once at startup rather than threading a root through forty call
# sites. A folder that already has a manifest is resumed where it stands; a run started from the project
# root gets its own dated folder, so two runs never overwrite each other.
PROJECT = Path(__file__).resolve().parent
WORKSPACE = Path.cwd().resolve()
# Which issue a written-down lesson came from. The lesson store itself is global - what one run learned
# about a tight two-hander belongs to the next run, not to this folder.
os.environ.setdefault("COMIC_ISSUE_DIR", str(WORKSPACE))
# `python comic_orchestrator.py [pages] [--issue NAME]`: the pages argument resumes a run in place,
# --issue names the folder a new run gets instead of the story-derived slug.
NAMED_ISSUE = ""
for i, a in enumerate(sys.argv):
    if a == "--issue" and i + 1 < len(sys.argv):
        NAMED_ISSUE = sys.argv.pop(i + 1)
        sys.argv.pop(i)
        break
    if a.startswith("--issue="):
        NAMED_ISSUE = a.split("=", 1)[1]
        sys.argv.pop(i)
        break


def _pop_arg(name: str):
    """`--note "what I saw"` in or out of argv, so a fix option's value is never mistaken for a page list."""
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 >= len(sys.argv):
            raise SystemExit(f"{name} needs a value.")
        value = sys.argv[i + 1]
        del sys.argv[i:i + 2]
        return value
    return None


# The post-process: `--page 2 --panel 4 --note "she has two right arms"`. One panel a person looked at,
# fixed in a copy of the issue so the drawn one survives the attempt (see tools/fix_issue.py). Popped out
# of argv here because a bare `2` is what the page-range parser reads as "page 2 of the book".
FIX_PAGE, FIX_PANEL, FIX_NOTE = (_pop_arg(a) for a in ("--page", "--panel", "--note"))
_missing = [n for n, v in (("--page", FIX_PAGE), ("--panel", FIX_PANEL), ("--note", FIX_NOTE)) if v is None]
if _missing and len(_missing) != 3:
    raise SystemExit("A panel fix needs --page N --panel K and --note \"what you saw\" together "
                     f"(missing: {', '.join(_missing)}). The issue is copied to <name>_fixN and worked "
                     "there; the original folder is never written to.")
if FIX_NOTE is not None:
    try:
        FIX_PAGE, FIX_PANEL = int(FIX_PAGE), int(FIX_PANEL)
    except ValueError:
        raise SystemExit("--page and --panel take whole numbers.")
FIXING = FIX_NOTE is not None
DRY_RUN = "--dry-run" in sys.argv or bool(os.environ.get("COMIC_FIX_DRY"))


def _issue_dirname() -> str:
    """The story's title as a slug, today's date, and a counter if the name is taken.

    Only for unnamed runs. `--issue NAME` skips this entirely and uses NAME as a stable address. Kept
    free of any real example: this text ends up in shell output, and a title that a director agent can
    see is a title it will reuse for a story that never mentioned it.
    """
    title = ""
    for src in (WORKSPACE / "story.md", PROJECT / "story.md"):
        if src.exists():
            text = src.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^#\s+(.+?)\s*$", text, re.M) or re.search(
                r"(?i)^\s*(?:\*\*)?title(?:\*\*)?\s*[:=]\s*(.+?)\s*$", text, re.M)
            if m:
                title = m.group(1)
            break
    slug = re.sub(r"[^A-Za-z0-9]+", "", title).rstrip("0123456789")[:32] or "issue"
    stem, n = f"{slug}_{date.today():%Y-%m-%d}", 1
    while (PROJECT / (stem if n == 1 else f"{stem}-{n}")).exists():
        n += 1
    return stem if n == 1 else f"{stem}-{n}"


if WORKSPACE == PROJECT and not (WORKSPACE / "comic_manifest.json").exists():
    WORKSPACE = (PROJECT / NAMED_ISSUE if NAMED_ISSUE else PROJECT / _issue_dirname())
    NEW_ISSUE = True
else:
    NEW_ISSUE = False
WORKSPACE.mkdir(parents=True, exist_ok=True)
if not (WORKSPACE / "story.md").exists() and (PROJECT / "story.md").exists():
    shutil.copy(PROJECT / "story.md", WORKSPACE / "story.md")  # start from the draft, not from nothing
os.chdir(WORKSPACE)
if FIXING:
    # The one run that must not work where it started. A fix asks the model for a picture, and a picture
    # is a coin flip against the one already on the page, so the issue is copied first and the original
    # is left exactly as it was. `_fix2` copies from the pristine issue, not from `_fix1`: a second
    # attempt starts from what shipped, not from what the first attempt did to it.
    SOURCE = pristine(WORKSPACE)
    FIX_DEST = fix_folder(SOURCE)
    if DRY_RUN:
        print(f"DRY RUN: would copy {SOURCE} to {FIX_DEST} and fix page {FIX_PAGE} panel {FIX_PANEL} "
              f"there. Nothing was written.\n\nThe brief that would be handed over:\n\n"
              + fix_brief(FIX_PAGE, FIX_PANEL, FIX_NOTE, SOURCE, FIX_DEST), flush=True)
        raise SystemExit(0)
    WORKSPACE = copy_issue(SOURCE, FIX_DEST)
    os.chdir(WORKSPACE)
    # Say it again after the copy, because the guard that keeps a fix run honest reads this to know which
    # folder it is allowed to write: without it the run owns the original again and the copy protects
    # nothing. Reads are still open both ways - comparing against the drawn page is the point of the copy.
    os.environ["COMIC_ISSUE_DIR"] = str(WORKSPACE)
    print(f"Fixed copy: {WORKSPACE}   (original left untouched: {SOURCE})", flush=True)
# Say where the work is going, and say truly: an issue is judged by its folder, and the way back into a
# half-finished one is to run this script from inside it.
RESUMING = (WORKSPACE / "comic_manifest.json").exists()
print(("Created " if NEW_ISSUE else "Working in ") + str(WORKSPACE)
      + ("   (continuing the comic in this folder - run it from here to resume)" if RESUMING else
         "" if NEW_ISSUE else "   (a new issue in this folder)"), flush=True)

# `--probe` (or COMIC_PROBE=1) decides and reports the folder, then stops before the MCP server, the
# model, or a single agent step. Without it, checking the folder logic means launching a real run - which
# really talks to the model server, really spends GPU, and really leaves a half-populated issue folder
# that the next run then inherits. Tests should never be able to do that by accident.
if "--probe" in sys.argv or os.environ.get("COMIC_PROBE"):
    print("PROBE: run root decided above; no server, no model, no agents.", flush=True)
    raise SystemExit(0)


class QwenSafeServerModel(OpenAIServerModel):
    def generate(self, messages, *args, **kwargs):
        fixed = list(messages)
        has_user = any(
            (m.get("role") if isinstance(m, dict) else m.role) in ("user", MessageRole.USER)
            for m in fixed
        )
        if not has_user:
            fixed.append(
                ChatMessage(
                    role=MessageRole.USER,
                    content=[{"type": "text", "text": "Execute the task described above."}],
                )
            )
        resp = super().generate(fixed, *args, **kwargs)
        # Guard against vLLM returning finish_reason='tool_calls' with empty content & tool_calls=None
        if not (resp.content or "").strip() and not getattr(resp, "tool_calls", None):
            retry_kwargs = dict(kwargs)
            extra = dict(retry_kwargs.get("extra_body") or getattr(self, "extra_body", {}) or {})
            extra["chat_template_kwargs"] = {"enable_thinking": False}
            retry_kwargs["extra_body"] = extra
            resp = super().generate(fixed, *args, **retry_kwargs)
        return resp


model = QwenSafeServerModel(
    model_id="qwen",
    api_base="http://192.168.1.178:8000/v1",
    api_key="EMPTY",
    max_tokens=65536,
    temperature=1.0,
    reasoning_effort="medium",
    extra_body={
        "top_p": 0.95,
        "top_k": 20,
        "chat_template_kwargs": {
            "enable_thinking": True,
            "preserve_thinking": False,
        },
    },
)


@tool
def copy_workspace_file(src_path: str, dst_path: str) -> str:
    """
    Copies an approved image file within the workspace (for example, copying
    'pages/page_01_panel_01_raw.png' to 'pages/page_01_panel_01_final.png') without re-rendering.

    Promoting a panel's raw art to its final is the moment the art is declared good, so the panel must
    have answered what lettering the picture carries (see `baked_text` on the panel): the words the model
    drew are the page's lettering, so an unanswered panel is an unreviewed one.

    Args:
        src_path: Workspace-relative source file path.
        dst_path: Workspace-relative destination file path.
    """
    src = (WORKSPACE / src_path).resolve()
    dst = (WORKSPACE / dst_path).resolve()
    if not src.is_relative_to(WORKSPACE) or not dst.is_relative_to(WORKSPACE):
        return "Error: Paths must stay inside workspace."
    if not src.is_file():
        return f"Error: Source file not found: {src_path}"
    if src.suffix.lower() != dst.suffix.lower():
        return (f"Error: {dst_path} is {dst.suffix} but {src_path} is {src.suffix}. Artwork is PNG now, "
                "so a copy across extensions is a lossy re-encode that leaves a twin file behind for the "
                f"next panel to pick up by accident. Copy to the same extension ({src.suffix}), and treat "
                "the file at its own path as the deliverable.")
    blocked = promotion_gate(dst_path)
    if blocked:
        return blocked
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return f"Copied {src_path} -> {dst_path}" + lessons_for_path(dst_path)


@tool
def inspect_image(image_path: str, prompt: str = "Describe what you see and check for visual issues.") -> str:
    """
    Inspects a workspace image (.png or .jpg) using the active vision-language model.
    Use this to verify wireframes, check raw/final panel artwork, read 0-100% bubble grid
    coordinates, and inspect rendered 150 DPI page previews.

    Args:
        image_path: Workspace-relative path to the image file (.png or .jpg).
        prompt: Specific visual inspection question or coordinate lookup instruction.
    """
    resolved = (WORKSPACE / image_path).resolve()
    if not resolved.is_relative_to(WORKSPACE):
        return f"Error: Path escapes workspace: {image_path}"
    if not resolved.is_file():
        return f"Error: Image file not found: {image_path}"

    with Image.open(resolved) as im:
        rgb_img = im.convert("RGB")
        rgb_img.thumbnail((768, 768))

    messages = [
        ChatMessage(
            role=MessageRole.USER,
            content=[
                {"type": "image", "image": rgb_img},
                {"type": "text", "text": prompt},
            ],
        )
    ]
    response = model.generate(messages, max_tokens=2048, temperature=0.1)
    # Whatever a previous run learned about this kind of picture, arriving with the picture.
    return (response.content or "") + lessons_for_path(image_path)


@tool
def read_story(file_path: str) -> str:
    """Read a local markdown, JSON, or text file from the workspace.
    Args:
        file_path: Relative path to the file (e.g., 'story.md' or 'comic_manifest.json').
    """
    target = (WORKSPACE / file_path).resolve()
    if not target.is_relative_to(WORKSPACE):
        raise ValueError(f"Path escapes workspace: {file_path}")
    if not target.is_file():
        available = [p.name for p in WORKSPACE.iterdir() if p.is_file()]
        raise FileNotFoundError(
            f"Could not find '{target}'. Files in {WORKSPACE}: {available}"
        )
    return target.read_text(encoding="utf-8")


@tool
def write_workspace_file(file_path: str, content: str) -> str:
    """Write or update a UTF-8 text or JSON file inside the workspace (such as 'comic_manifest.json').
    Args:
        file_path: Workspace-relative file path (e.g., 'comic_manifest.json').
        content: Complete UTF-8 text or JSON string to write.
    """
    target = (WORKSPACE / file_path).resolve()
    if not target.is_relative_to(WORKSPACE):
        raise ValueError(f"Path escapes workspace: {file_path}")
    if target.suffix.lower() == ".json":
        parsed = json.loads(content)
        content = json.dumps(parsed, indent=2)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Wrote {file_path} ({len(content)} bytes)."


library = SkillLibrary(roots=[str(PROJECT / "skills")])

# Every role writes state, so every role gets the same manifest pair from one place. An agent the skills
# tell to record something has to be holding the tool that records it: the illustrator was told to write
# `qc_flags`, `face_boxes` and the `baked_text` answer without being given `edit_manifest`, so each of
# those instructions became a retry loop it had no way to win.
manifest_tools = [show_manifest, edit_manifest]

# What one run learned belongs to every run after it, so the pen is in every hand. The one rule that
# matters is where a finding goes: into the store, not into the final answer. A finding long enough to
# matter is usually long enough to be truncated in a final answer, and half a lesson is worse than none
# because the next agent has no way to tell it is missing anything.
discovery_tools = [note_discovery, show_discoveries]

# The launcher lives with the code, but the pictures it makes belong to the issue: PROJECT tells it
# where `utils/klein4b.py` is, WORKSPACE tells it where images and refs belong. Without the second,
# "pages/x.png" would mean the project root to the generator and the issue folder to every other tool.
server = StdioServerParameters(
    command=sys.executable,
    args=[str(PROJECT / "diffsynth-media-generator" / "server.py")],
    cwd=str(WORKSPACE),
    env={**os.environ, "COMIC_PROJECT_DIR": str(PROJECT), "COMIC_MEDIA_DIR": str(WORKSPACE)},
)

_orig_session_init = mcp.ClientSession.__init__
_sig = inspect.signature(_orig_session_init)


def _patched_session_init(self, *args, **kwargs):
    bound = _sig.bind(self, *args, **kwargs)
    bound.apply_defaults()
    bound.arguments["read_timeout_seconds"] = timedelta(seconds=300)
    return _orig_session_init(*bound.args, **bound.kwargs)


mcp.ClientSession.__init__ = _patched_session_init


def run_tokens(out) -> int:
    """What one page conversation cost, read from whichever token API this version of the framework has.

    The result object has moved this once already - it is `token_usage.total_tokens` now, and used to be a
    `get_total_tokens()` method - and reading it through one hard-coded name is how the per-page token
    line went quiet without ever raising an error. Both spellings are tried, and a result that reports no
    usage is zero, not a crash: the cost of a page is worth printing, but never worth failing a run.
    """
    usage = getattr(out, "token_usage", None)
    if usage is not None:
        return int(getattr(usage, "total_tokens", 0) or 0)
    return int(getattr(out, "get_total_tokens", lambda: None)() or 0)


with ToolCollection.from_mcp(server, trust_remote_code=True) as tc:
    # Two single-job specialists. Each one gets only the tools its own skill describes, so it cannot
    # drift into another's work: layout writes data, illustrator writes pixels.
    page_layout = build_agent(
        library,
        agent_cls=ToolCallingAgent,
        name="page_layout",
        description=(
            "Plans ONE comic page: reads the story, writes page_goal, chooses the grid and per-panel beats, "
            "and authors the dialogue lines the illustrator draws into the panel. Follow "
            "skills/comic-page-layout."
        ),
        model=model,
        instructions="You lay out ONE comic page at a time and write its beats and dialogue lines into comic_manifest.json. You never draw, and you never place text: the words you write are drawn into the panel by the illustrator. When a page teaches you something the skill does not say, write it down with note_discovery (role page_layout) before you finish - never paste a long finding into your final answer, where it gets truncated. Load and follow the comic-page-layout skill.",
        tools=[plan_comic_page, inspect_image, read_story, *manifest_tools, *discovery_tools],
        max_steps=25,
        # One tool call at a time, always. The framework runs every tool call in one reply through a
        # thread pool by default, and almost nothing here is safe to race: two generate_image/edit_image
        # calls hit one GPU behind one stdio MCP session that has no queue, and two manifest edits both
        # start from the same read and the later save silently erases the earlier one - no error, so a
        # batch that "succeeded" is the dangerous case, not the safe one. Serialization is the rule the
        # skills state; this argument is what stops an agent from testing it.
        max_tool_threads=1,
    )

    illustrator = build_agent(
        library,
        agent_cls=ToolCallingAgent,
        name="illustrator",
        description=(
            "Turns ONE planned panel into finished artwork at the panel's recommended_px using FLUX.2 Klein 4B "
            "(generate_image for character sheets, edit_image for panels passing only that panel's `cast` sheets "
            "as references), drawing the panel's dialogue, captions and sound effects into the picture itself, "
            "inspects the result, renders its panel PDF and promotes it with copy_workspace_file. Follow "
            "skills/klein4b-prompting."
        ),
        model=model,
        instructions="You generate comic artwork for ONE panel or character sheet per task, at the exact "
                     "pixel size given in the manifest. You never plan layouts, and the words you draw are the "
                     "ones the panel's `lines` already gave you - never reword them. What you saw on the panel "
                     "you just drew is data only you can write: "
                     "record `qc_flags`, the `baked_text` answer and `face_boxes` with edit_manifest - "
                     "copy_workspace_file refuses to promote a panel whose `baked_text` answer is missing, "
                     "so answer it and promote again rather than retrying the copy. When a drawing teaches "
                     "you something the skill does not say - a phrasing that fights the model, a pose that "
                     "always comes out wrong - write it down with note_discovery (role illustrator) rather "
                     "than pasting it into your final answer. Load and follow the "
                     "klein4b-prompting skill.",
        tools=[*tc.tools, inspect_image, copy_workspace_file, render_comic_panel,
               *manifest_tools, *discovery_tools],
        max_steps=50,
        # The MCP image server is one model on one GPU with no request queue: two renders issued in one
        # reply are two claims on the same weights, and the loser comes back empty or times out. Draw
        # one picture, read the report, then draw the next.
        max_tool_threads=1,
    )


    manager = build_agent(
        library,
        agent_cls=ToolCallingAgent,
        name="comic_director",
        description="Runs the issue as a manager: owns comic_manifest.json state, delegates each page to page_layout and illustrator, assembles the page from its finished panels, inspects every preview, and compiles the PDF.",
        model=model,
        tools=[
            merge_comic_pdf,
            read_story,
            write_workspace_file,
            inspect_image,
            page_brief,
            render_comic_page,
            *manifest_tools,
            *discovery_tools,
        ],
        managed_agents=[page_layout, illustrator],
        # One page per conversation, so one conversation never needs two hundred steps: the driver runs
        # this agent once per page with its own brief and step cap (see the page loop below).
        max_steps=50,
        verbosity_level=2,
        # A managed agent runs as a tool, so two delegated agents in one reply would run two panels -
        # and two manifest edits - at once. One thing at a time, here as everywhere.
        max_tool_threads=1,
        instructions=PROJECT.joinpath("AGENTS.md").read_text(encoding="utf-8"),
    )

    # One conversation per page. Everything the issue knows lives in comic_manifest.json, so a page does
    # not have to be remembered: each run is handed a brief derived from the files on disk (this page's
    # real state, the last page's recap, where the book stands) and forgets everything the moment its page
    # is done. That is what keeps page 18 no more expensive than page 1. Run as one long conversation, a
    # book re-sends every report it ever received on every step, which is how a single panel ends up
    # costing forty thousand input tokens before it has drawn anything - and the manifest was never
    # supposed to be the only part of the pipeline that stayed affordable.
    PAGE_FLOW = (
        "Delegate in order: page_layout plans this page (goal, grid, beats, cast, dialogue lines). Then "
        "work its panels ONE AT A TIME, in order, never starting the next before the current one is "
        "finished. One delegation is one panel: never send illustrator a task that names more than one "
        "panel, and never draw a page's worth of art before any of it is rendered into a panel PDF - art "
        "for panels 1-4 with no panel PDF on any of them is four unfinished panels, not one finished "
        "page. For the current "
        "panel: illustrator draws it at its recommended_px - a canvas bigger than the frame, composition "
        "and faces inside the middle so the frame window only cuts bleed - passing only that panel's "
        "`cast` as reference sheets (never the whole roster, or the model draws the extras), drawing the "
        "words in that panel's `lines` into the picture as balloons, caption boxes and sound effects, and "
        "recording "
        "its `face_boxes`; illustrator then renders that one panel with render_comic_panel, which turns "
        "the promoted art into its panel PDF; then you inspect_image that panel's own preview before calling "
        "it done. A panel is finished only when its panel PDF exists and the words it drew are the words "
        "its `lines` authored: a panel whose art is done but whose lines were never drawn in is half "
        "finished, and it is the half that looks finished. Only when every panel on the page is finished "
        "do you assemble "
        "the page with render_comic_page, which places the finished panel PDFs and names any panel that "
        "is missing or stale; then inspect_image the page preview yourself. Check that no face is "
        "cut off by the frame, that every word on the page is a word the page's `lines` or `page_elements` "
        "authored, and that the number of people in every "
        "panel is the number its `cast` asked for - a character drawn twice is the mistake a reader "
        "notices first. "
        "Route what a panel reports instead of absorbing it: a `redraw` goes back to illustrator (one "
        "edit pass, or a second take with the figures moved where the lettering has clear paper), a `split` or a "
        "plan-time advisory about the page's rhythm goes back to page_layout to cut the "
        "page into more panels or give the exchange a bigger frame, and nothing counts as fixed until "
        "re-rendering that panel stops reporting it. A `qc_flags` entry is a debt the drawing owes, so it "
        "goes back to illustrator and is closed by the redraw, never by a text edit. Illustrator answers "
        "what the panel's lettering says (`baked_text`) before promoting, because that answer is the "
        "record of which words the picture actually carries. "
        "Change manifest values one at a time with edit_manifest, never by rewriting the file. Finish by "
        "reporting, in two sentences: what this page now holds, and any debt still open on it."
    )

    # `python comic_orchestrator.py 12-20` runs one stretch of pages; no argument runs the book. Both
    # are a list of conversations, decided from the manifest by page_order().
    wanted = parse_pages(next((a for a in sys.argv[1:] if not a.startswith("-")), ""))
    manifest_path = WORKSPACE / "comic_manifest.json"
    manifest = (json.loads(manifest_path.read_text(encoding="utf-8"))
                if manifest_path.exists() else {})
    if not FIXING and not manifest.get("pages") and not manifest.get("page_count"):
        # A brand new issue gets one conversation of its own: read the story, decide how many pages it
        # is, split it into a page map, draw the cast. This is the only run that needs the whole story in
        # mind at once, so it is the only run that pays for it.
        print("=== setup: story, manifest, page map, cast sheets ===", flush=True)
        manager.run(
            "Read 'story.md'. Create 'comic_manifest.json' once with write_workspace_file: title, "
            "style_bible, location, characters (id, name, ref_image, prompt_traits), **page_count** (how "
            "many interior pages this issue has) and **page_map** - one line per page saying what "
            "happens on it, in reading order, so every later page can be briefed without re-reading the "
            "story. Then have illustrator build one reference sheet per character, since every panel "
            "depends on a consistent cast, and inspect each one. Stop when the cast sheets exist and the "
            "manifest is written: no page is planned or drawn in this run.",
            max_steps=30,
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if not int(manifest.get("page_count") or 0) and not wanted:
        print("NOTE no page_count in the manifest - working the pages it already has. Ask the director "
              "to write page_count and page_map, or the book stops where the planning stopped.", flush=True)
    if FIXING:
        # One panel, one conversation: a look, one illustrator task, and the two re-renders that follow.
        print(f"=== fix: page {FIX_PAGE} panel {FIX_PANEL} of {SOURCE.name} - working in {WORKSPACE.name} ===",
              flush=True)
        out = manager.run(fix_brief(FIX_PAGE, FIX_PANEL, FIX_NOTE, SOURCE, WORKSPACE), max_steps=30)
        preview = WORKSPACE / f"page_{FIX_PAGE:02d}_preview.png"
        print(f"=== fix finished ({run_tokens(out)} tokens). Look at: {preview}\n"
              f"    The original is untouched at {SOURCE}.\n"
              f"    Run the same command again for another attempt - it copies from the original again, "
              f"so a bad attempt costs a folder and nothing else. ===", flush=True)
        raise SystemExit(0)

    worked = []
    for n in page_order(manifest, wanted):
        # Re-read every time: the page that just finished changed the file, and the next brief has to
        # describe the book as it is now, not as it was when this script started.
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not wanted and page_complete(manifest, n):
            # Restarting a half-finished issue must not pay for the pages that are already done. Naming a
            # page on the command line is how you say you want one worked anyway.
            print(f"=== page {n}: already drawn and assembled - skipping ===", flush=True)
            continue
        print(f"=== page {n} ===", flush=True)
        for attempt in (1, 2):
            try:
                out = manager.run(f"{compose_brief(manifest, n)}\n\n{PAGE_FLOW}",
                                  return_full_result=True, max_steps=40)
            except Exception as exc:      # MaxStepsError, a server hiccup, a refused final answer
                # One unfinished page must not cost the rest of the run: the page is resumable, because the
                # work is in the manifest and not in the conversation that just died.
                print(f"--- page {n} stopped: {type(exc).__name__}: {exc}\n"
                      f"    nothing is lost - re-run this script with '{n}-{n}' to finish it, "
                      f"then continue from {n + 1} ---", flush=True)
                raise SystemExit(1)
            # A page is finished when the files say so, not when a conversation ended. Running out of steps
            # is not an error to the agent framework - it only records `max_steps_error` on the result - so
            # a page that stopped thinking looked exactly like a page that finished, and the book advanced
            # to the next page with this one's bubbles still unwritten. The second conversation gets the
            # same brief, which now carries what the files say is still missing.
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if page_complete(manifest, n):
                break
            print(f"--- page {n} is not finished"
                  + (" - the conversation ran out of steps -"
                     if getattr(out, "state", "") == "max_steps_error" else " -")
                  + " " + page_status(manifest, n), flush=True)
            if attempt == 2:
                print(f"    nothing is lost - re-run this script with '{n}-{n}' to finish it, "
                      f"then continue from {n + 1}", flush=True)
                raise SystemExit(1)
            print("    one more conversation to finish it, briefed from the files", flush=True)
        worked.append(n)
        got = run_tokens(out)
        print(f"--- page {n} done" + (f": {got:,} tokens in this conversation" if got else "")
              + " ---", flush=True)
    if not worked:
        print("Nothing needed work: every page the manifest has is drawn and assembled. "
              "Name a page ('3' or '1-4') to rework one.", flush=True)
    print("=== compile ===", flush=True)
    result = manager.run(
        "Compile the issue. Read the manifest with show_manifest, then merge every page that exists with "
        "merge_comic_pdf, cover first. If it reports missing pages or open QC, list which instead of "
        "fixing them. Report the PDF path and the page count.",
        max_steps=10,
    )
    print(result, flush=True)

