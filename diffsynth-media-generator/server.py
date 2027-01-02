import asyncio
import os
import re
import sys
from pathlib import Path
from pydantic import BaseModel
from mcp.server.fastmcp import FastMCP, Context

SERVER_DIR = Path(__file__).resolve().parent
# Two roots, because the code and the artwork it produces do not necessarily live together: PROJECT_DIR
# holds `utils/klein4b.py`, MEDIA_DIR is where a relative "pages/x.jpg" belongs. The orchestrator sets
# both when an issue has its own folder; launched on its own, the server just uses the current directory
# for both, as it always did.
PROJECT_DIR = Path(os.environ.get("COMIC_PROJECT_DIR") or Path.cwd()).resolve()
MEDIA_DIR = Path(os.environ.get("COMIC_MEDIA_DIR") or PROJECT_DIR).resolve()
UTILS_DIR = PROJECT_DIR / "utils"
LOG_FILE = SERVER_DIR / "diffsynth_worker.log"

# Which model draws the panels. SenseNova bakes its own lettering, so it is the default; the Klein
# worker stays on disk as the rollback, and COMIC_IMAGE_BACKEND=klein selects it without touching
# this file. Worker names have drifted between klein4b.py and klein4B.py, so take whichever is
# actually there rather than making the launcher platform-dependent.
BACKENDS = {"sensenova": ["sensenova*.py"], "klein": ["klein4[bB].py", "klein*.py"]}
BACKEND = (os.environ.get("COMIC_IMAGE_BACKEND") or "sensenova").strip().lower()
IMAGE_SCRIPT = next(
    (p for pat in BACKENDS.get(BACKEND, [f"{BACKEND}.py"]) for p in UTILS_DIR.glob(pat)),
    UTILS_DIR / f"{BACKEND}.py",
)
IMAGE_EXT = "png"  # the house rule: a render lands at output.png, lossless, whatever drew it

# An edit of a panel is recognised by identity, not by wording. The run phrases these a dozen ways -
# "tail-only lettering fix on this comic panel", "targeted fix on this exact comic panel", "fix ONLY
# the left-right order of the two figures" - and a prompt-matching test missed every one of them, so
# the trim and the kept canvas silently never happened. What cannot vary is which panel goes in and
# which panel comes out: same panel in, same panel out means this request redraws a panel from itself.
def panel_id(path: str) -> str:
    """page_NN_panel_KK for panel artwork, '' for anything else."""
    m = re.search(r"page_(\d+)_panel_(\d+)", os.path.basename(path or ""), re.I)
    return "p%s/%s" % (m.group(1).zfill(2), m.group(2)) if m else ""


def is_panel_edit(image_paths: list, output: str) -> bool:
    """True when the request feeds a panel's own artwork back out as that same panel's new canvas."""
    if not image_paths:
        return False
    first = panel_id(media(image_paths[0]))
    return bool(first) and first == panel_id(canvas_of(output))


def media(path: str) -> str:
    """Resolve a path the way the tools mean it: relative to the issue being made."""
    return str((MEDIA_DIR / path).resolve()) if not os.path.isabs(path) else path


def canvas_of(output: str) -> str:
    """Where this output path lands on disk. Tools pass it without an extension, so add the house one."""
    path = media(output)
    return path if path.lower().endswith((".jpg", ".jpeg", ".png")) else path + "." + IMAGE_EXT


def preserve_previous(source: str, output: str, is_edit: bool = True) -> str:
    """Keep, or throw away, the canvas a panel is about to replace.

    Every draw overwrites `page_NN_panel_YY_raw.jpg`, which is why a panel can quietly go to mud: the
    before picture never survives to compare with the after one. On a fix pass it is moved aside to
    `_prev.jpg` - a rename that leaves a same-size, same-geometry pair, the only comparison that can
    tell a careful edit from a re-synthesised frame. (The panel's `_preview.png` cannot: it is the
    frame cropped out of the canvas and resampled to print size, where cropping and blur look alike.)

    On a fresh take the discarded canvas is deleted instead. A redraw is the pipeline deciding the
    edit path was hopeless and starting over; measuring the new frame against one that was just thrown
    away would be a verdict about an attempt nobody means to continue.

    The canvas is COPIED, never moved, and the copy is named from the panel being replaced rather than
    from the output filename - discovery #7 and #14 found that a render which dies halfway through
    leaves nothing at its output path, so a panel that was fine before the pass is simply gone after
    it. Renaming the canvas aside was the same failure wearing a better hat: the picture moved to
    `_prev.png` and the panel's own path went empty. Copying leaves the panel exactly as it was if the
    render dies, and the worker overwrites the canvas on success, which is when the pair is wanted.
    """
    import shutil

    canvas = canvas_of(source)
    root, ext = os.path.splitext(canvas_of(output))
    prev = next((root[: -len(s)] + "_prev" + ext for s in ("_raw", "_edit") if root.endswith(s)), "")
    if not prev:
        return ""
    if not is_edit:
        if os.path.isfile(prev):
            os.remove(prev)
            return "!" + prev
        return ""
    if not os.path.isfile(canvas):
        return ""
    shutil.copy2(canvas, prev)
    return prev

mcp = FastMCP("diffsynth-media")

class MediaResult(BaseModel):
    type: str
    path: str

async def _run_klein4b_async(
    prompt: str,
    output: str,
    width: int,
    height: int,
    seed: int,
    image_paths: list[str],
    ctx: Context,
) -> None:
    if not IMAGE_SCRIPT.is_file():
        raise FileNotFoundError(f"Worker script not found: {IMAGE_SCRIPT}")

    editing = is_panel_edit(image_paths, output)
    kept = preserve_previous(image_paths[0] if image_paths else "", output, editing)
    if kept.startswith("!"):
        print(f"discarded canvas dropped - this is a fresh take: {os.path.basename(kept[1:])}",
              file=sys.stderr)
    elif kept:
        print(f"previous canvas kept for comparison: {os.path.basename(kept)}", file=sys.stderr)

    cmd = [
        sys.executable,
        "-u",
        str(IMAGE_SCRIPT),
        "-P", prompt,
        "-O", output,
        "-W", str(width),
        "-H", str(height),
        "-E", str(seed),
        "-x", IMAGE_EXT,
    ]

    # An edit of a panel takes that panel and nothing else. Character sheets are how a panel is drawn
    # in the first place, but passing them again on a fix tells the model to re-synthesise the whole
    # frame instead of leaving the untouched pixels alone - which is how two well-meant passes turn a
    # good panel to mud. Trim the extras and say so, rather than trusting every caller to remember.
    if editing and len(image_paths) > 1:
        print("trimmed %d extra reference image(s): an edit of a panel takes that panel alone"
              % (len(image_paths) - 1), file=sys.stderr)
        image_paths = image_paths[:1]

    for img_path in image_paths:
        resolved_img = media(img_path)
        if not os.path.isfile(resolved_img):
            raise FileNotFoundError(f"Reference image not found: {resolved_img}")
        cmd.extend(["-I", resolved_img])

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["TQDM_DISABLE"] = "1"
    env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    env["DIFFSYNTH_SKIP_DOWNLOAD"] = "True"

    with open(LOG_FILE, "a", encoding="utf-8", errors="replace") as log_f:
        log_f.write(
            f"\n=== START {IMAGE_SCRIPT.name} | size={width}x{height} | seed={seed} | refs={len(image_paths)} | prompt={prompt!r} ===\n"
        )
        log_f.flush()

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(PROJECT_DIR),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=log_f,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )

        elapsed = 0
        while proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                elapsed += 5
                await ctx.report_progress(
                    progress=elapsed,
                    total=120,
                    message=f"Rendering {IMAGE_SCRIPT.name} ({elapsed}s elapsed)...",
                )

        log_f.write(f"\n=== END {IMAGE_SCRIPT.name} | exit={proc.returncode} ===\n")
        log_f.flush()

    if proc.returncode != 0:
        tail = LOG_FILE.read_text(encoding="utf-8", errors="replace")[-2000:]
        raise RuntimeError(f"{IMAGE_SCRIPT.name} failed (exit {proc.returncode}):\n{tail}")

    if kept and not kept.startswith("!"):
        # The fix pass is over and both canvases exist, so this is the only moment the pass can be
        # measured: how much of a frame it was told to leave alone actually moved. A picture that
        # still looks finished is exactly what a re-synthesis looks like, so it has to be measured
        # rather than asked about. Never let the measurement cost the render.
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from tools.edit_damage import record
            facts = record(kept, canvas_of(output))
            print("fix pass measured: %s -> %s %s" % (os.path.basename(kept),
                  os.path.basename(canvas_of(output)), facts or "not measured"), file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - no measurement is better than a failed page
            print(f"fix pass not measured ({type(exc).__name__})", file=sys.stderr)

@mcp.tool()
async def generate_image(
    prompt: str,
    output: str,
    ctx: Context,
    width: int = 832,
    height: int = 480,
    seed: int = 42,
) -> MediaResult:
    """
    Generates a brand-new image from text only (no reference images).
    Use this for initial character turnaround sheets or standalone establishing shots.
    Pass `output` without file extension (e.g. 'refs/char_01'). Saves as .png.
    """
    clean_output = str(Path(output).with_suffix(""))
    out_base = media(clean_output)
    os.makedirs(os.path.dirname(out_base), exist_ok=True)

    await _run_klein4b_async(
        prompt=prompt,
        output=out_base,
        width=width,
        height=height,
        seed=seed,
        image_paths=[],
        ctx=ctx,
    )
    return MediaResult(type="image", path=f"{out_base}.{IMAGE_EXT}")

@mcp.tool()
async def edit_image(
    prompt: str,
    images: str,
    output: str,
    ctx: Context,
    width: int = 832,
    height: int = 480,
    seed: int = 42,
) -> MediaResult:
    """
    Generates or edits an image using one or more reference images via FLUX.2 Klein 4B.
    `images` MUST be a comma-separated string of existing workspace image paths
    (e.g. 'refs/char_01.png' or 'pages/page_01_panel_01_final.png, refs/char_01.png').
    Pass `output` without file extension (e.g. 'pages/page_01_panel_01_raw'). Saves as .png.
    """
    image_list = [p.strip() for p in images.split(",") if p.strip()]
    if not image_list:
        raise ValueError("edit_image requires at least one image path in `images` (comma-separated string).")

    if re.search(r"(^|[\\/])refs[\\/]", str(output), re.I):
        raise ValueError(
            "Reference sheets are generated, never edited. An edit pass re-synthesises the whole sheet, "
            "which is what makes an edited sheet come back muddy with a face that drifted: a bad view is "
            "not a local defect that can be painted out. Call generate_image with the sheet prompt "
            "rewritten to say what the view must show, or with a different seed - see the klein4b-prompting "
            f"skill, Stage 1. ({output})")

    clean_output = str(Path(output).with_suffix(""))
    out_base = media(clean_output)
    os.makedirs(os.path.dirname(out_base), exist_ok=True)

    await _run_klein4b_async(
        prompt=prompt,
        output=out_base,
        width=width,
        height=height,
        seed=seed,
        image_paths=image_list,
        ctx=ctx,
    )
    return MediaResult(type="image", path=f"{out_base}.{IMAGE_EXT}")

if __name__ == "__main__":
    mcp.run()
