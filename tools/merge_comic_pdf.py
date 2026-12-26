import os
import pymupdf as fitz # PyMuPDF
from smolagents import tool

from .discoveries import discoveries_for
from .manifest_edit import _load


@tool
def merge_comic_pdf(page_numbers: list, output_pdf: str = "comic_issue_01.pdf",
                    manifest_path: str = "comic_manifest.json") -> str:
    """
    Merges approved single-page PDFs into a final multi-page print-ready comic PDF.
    Pass 0 first to give the issue its cover (pages/page_00.pdf); a missing cover fails loudly.
    Any panel still carrying `qc_flags` (an extra arm, a malformed hand, a face that came out wrong)
    is listed in the result, so a drawing problem cannot slip into the book unnoticed.

    Args:
        page_numbers: Ordered list of page integers, cover first (e.g. [0, 1, 2, 3, 4]).
        output_pdf: Output filename for the compiled issue.
        manifest_path: Project manifest to read open `qc_flags` from.
    """
    merged = fitz.open()
    for pnum in page_numbers:
        pfile = f"pages/page_{int(pnum):02d}.pdf"
        if not os.path.exists(pfile):
            merged.close()
            return f"Error: Missing {pfile}."
        with fitz.open(pfile) as src:
            merged.insert_pdf(src)
    merged.save(output_pdf)
    merged.close()
    flags = []
    if os.path.exists(manifest_path):
        for pnum, pg in _load(manifest_path).get("pages", {}).items():
            for pid, p in pg.get("panels", {}).items():
                flags += [f"page {pnum} panel {pid}: {f}" for f in p.get("qc_flags") or []]
                if p.get("redraw"):
                    flags.append(f"page {pnum} panel {pid}: lettering cannot be set in this drawing - "
                                 f"{p['redraw'].get('reason', 'needs a second take')}")
                if p.get("split"):
                    flags.append(f"page {pnum} panel {pid}: too many words for one panel - "
                                 f"{p['split'].get('reason', 'needs another panel')}")
    return (f"Compiled {len(page_numbers)} pages into {output_pdf}."
            + (f" QC STILL OPEN - {len(flags)} panel(s) were drawn with known problems: "
               + "; ".join(flags) + ". Fix the drawing and re-render those pages." if flags else "")
            + discoveries_for("director", ["assembly", "pdf"] +
                              (["qc_flags"] if flags else [])))
