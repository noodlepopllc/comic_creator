import asyncio
import os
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

# The worker's name has drifted between klein4b.py and klein4B.py; take whichever is actually there so
# the launcher does not quietly become platform-dependent.
IMAGE_SCRIPT = next(iter(UTILS_DIR.glob("klein4[bB].py")), UTILS_DIR / "klein4b.py")


def media(path: str) -> str:
    """Resolve a path the way the tools mean it: relative to the issue being made."""
    return str((MEDIA_DIR / path).resolve()) if not os.path.isabs(path) else path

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

    cmd = [
        sys.executable,
        "-u",
        str(IMAGE_SCRIPT),
        "-P", prompt,
        "-O", output,
        "-W", str(width),
        "-H", str(height),
        "-E", str(seed),
    ]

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
    Pass `output` without file extension (e.g. 'refs/char_01'). Saves as .jpg.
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
    return MediaResult(type="image", path=f"{out_base}.jpg")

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
    (e.g. 'refs/char_01.jpg' or 'pages/page_01_panel_01_final.jpg, refs/char_01.jpg').
    Pass `output` without file extension (e.g. 'pages/page_01_panel_01_raw'). Saves as .jpg.
    """
    image_list = [p.strip() for p in images.split(",") if p.strip()]
    if not image_list:
        raise ValueError("edit_image requires at least one image path in `images` (comma-separated string).")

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
    return MediaResult(type="image", path=f"{out_base}.jpg")

if __name__ == "__main__":
    mcp.run()
