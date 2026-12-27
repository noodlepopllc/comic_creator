"""Publish the study as a traceability matrix: requirement -> work -> evidence, on one wiki page.

    python studies/sensenova/publish.py            # after every scoring pass

A traceability matrix is what makes "how was this requirement met" answerable at a glance, so the
page IS the matrix. Both sides are data, not prose:

  traceability.csv        requirement side, authored by hand: question, threshold, which arm and
                          which child ticket did the work, how many evidence rows are needed, and
                          which evaluator decides pass/fail.
  results/measurement.csv evidence side, written by score.py: one row per render.

The page is regenerated whole from those two files, so it cannot drift and re-running is idempotent.
Renders are attached to the page rather than committed: binaries are not versioned here, and an
attachment is a blob in the repository database, right next to the numbers describing it.

Ticket comments still carry the close-out summary: the page is the living document, a ticket is the
snapshot of one piece of work.

Fossil specifics, measured (fossil/kit/NOTES.md has the rest): body goes on stdin as bytes (text
mode would turn LF into CRLF and Markdown would collapse to one paragraph); -M only takes effect on
create, so the format is decided once, when the page is born; and this build's default format is
text/x-markdown, so the body is Markdown with <img> tags for the renders.
"""

from __future__ import annotations

import csv
import re
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
TRACE = HERE / "traceability.csv"
MEASURES = HERE / "results" / "measurement.csv"
REQUIREMENT = "9b2710ff20"
FOSSIL = str(ROOT / "fossil" / ("fossil.exe" if sys.platform == "win32" else "fossil"))


def fossil(*args: str) -> str:
    r = subprocess.run([FOSSIL, *args], cwd=str(ROOT), capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return ((r.stdout or "") + (r.stderr or "")).strip()


def wiki(action: str, page: str, text: str) -> str:
    args = [FOSSIL, "wiki", action, page] + (["-M", "text/x-markdown"] if action == "create" else [])
    r = subprocess.run(args, cwd=str(ROOT), input=text.encode("utf-8"), capture_output=True)
    return ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", "replace").strip()


def page_exists(page: str) -> bool:
    """Merely viewing /wiki/<name> leaves an "Empty Page" behind, so trust only an export that
    returns a body. A missing page says "not found", not "Error"."""
    out = fossil("wiki", "export", page, "-")
    return bool(out) and "not found" not in out and "no such wiki" not in out


def slug(words: int = 4) -> str:
    title = fossil("sql", f"SELECT title FROM ticket WHERE tkt_uuid LIKE '{REQUIREMENT}%'")
    if not title:
        sys.exit(f"requirement {REQUIREMENT} not found")
    keep = [w for w in re.split(r"\W+", title) if w][:words]
    return "-".join(w.lower() for w in keep) + "-artifacts"


def esc(text: str) -> str:
    """Markdown passes raw HTML through, so data must not smuggle in tags."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def cell(text: str) -> str:
    return esc(text).replace("|", "\\|")


# ---------------------------------------------------------------- requirement side

def need(threshold: str, n_rows: int) -> int:
    """>=4/5 read clean" or ">= 5 of 6 read clean" -> 4 / 5. With no threshold to read, one row."""
    m = re.search(r"--?>=\s*(\d+)\s*(?:/|of)\s*(\d+)", " " + (threshold or ""))
    return int(m.group(1)) if m else max(1, n_rows)


def exact_rate(rows: list[dict], req: dict | None = None) -> tuple[bool, str]:
    good = [r for r in rows if r.get("accuracy", "").startswith("EXACT")]
    want = need((req or {}).get("threshold", ""), len(rows))
    return len(good) >= want, f"{len(good)} of {len(rows)} rows exact, threshold {want}"


def cap_mm(rows: list[dict], req: dict | None = None) -> tuple[bool, str]:
    mins = [min(float(x) for x in r["cap_height_mm"].split(";") if x)
            for r in rows if r.get("cap_height_mm")]
    if not mins:
        return False, "no cap-height measurement yet"
    return min(mins) >= 2.0, f"smallest measured cap height {min(mins):.2f} mm, threshold 2.0 mm"


def layout_faults(r: dict) -> list[str]:
    """Why this render does not read clean, in the words an editor would use."""
    bad = []
    if (r.get("face_overlap") or "").startswith("yes"):
        bad.append("lettering on a face")
    if r.get("crosses_border") == "yes":
        bad.append("lettering crossing the panel border")
    return bad


def layout_rate(rows: list[dict], req: dict | None = None) -> tuple[bool, str]:
    """SenseNova composes its own lettering, so the question is whether the result reads well, not
    whether it hit a rectangle we authored. Faults are counted per render and named, because a bare
    fraction hides which rule the model keeps breaking."""
    if not rows:
        return False, "no renders measured yet"
    clean, why = 0, {}
    for r in rows:
        bad = layout_faults(r)
        if bad:
            why[" + ".join(bad)] = why.get(" + ".join(bad), 0) + 1
        else:
            clean += 1
    faults = "; ".join(f"{n} x {w}" for w, n in sorted(why.items(), key=lambda kv: -kv[1]))
    want = need((req or {}).get("threshold", ""), len(rows))
    return clean >= want, (f"{clean} of {len(rows)} renders read clean ({faults or 'no faults counted'}), "
                           f"threshold {want}")


def cost(rows: list[dict], req: dict | None = None) -> tuple[bool, str]:
    secs = [float(r["seconds"]) for r in rows if r.get("seconds") and r["arm"] != "LOAD"]
    vram = [float(r["peak_vram_mb"]) / 1024 for r in rows if r.get("peak_vram_mb")]
    if not secs:
        return False, "no renders timed yet"
    return True, (f"median {statistics.median(secs):.1f} s/panel, max {max(secs):.1f} s, "
                  f"peak {max(vram):.1f} GB (single model load excluded)")


def manual(rows: list[dict], req: dict | None = None) -> tuple[bool, str]:
    """No automated verdict for this question - but say what IS measured beside it, so a human is
    reading the page with the numbers in front of them instead of without."""
    coded = [r for r in rows if r.get("form_colour")]
    if coded:
        good = [r for r in coded if "(want" not in r["form_colour"] and "not found" not in r["form_colour"]]
        return len(good) >= len(coded), ("%d of %d rows colour their lettering forms as asked; the "
                                         "shape of each form (puffs, tails, corners) still needs a "
                                         "person to read it" % (len(good), len(coded)))
    return False, "needs a human verdict - no automated metric for this question"


def dropped(rows: list[dict], req: dict | None = None) -> tuple[bool, str]:
    """A question we stopped intending to answer. It is neither passed nor failing, and leaving it
    as failing would be a small lie that outlives the reason."""
    return False, "dropped from this study - " + str((req or {}).get("threshold", "")).strip()


EVALUATORS = {"exact_rate": exact_rate, "cap_mm": cap_mm, "layout_rate": layout_rate,
              "cost": cost, "manual": manual, "blind": manual, "dropped": dropped}


def evidence_for(row: dict, renders: list[dict]) -> list[dict]:
    prefixes = row["arm_prefix"].split("+")
    return [r for r in renders if any(r["arm"].startswith(p) for p in prefixes)]


def attached(page: str, name: str) -> bool:
    return (fossil("sql", "SELECT count(*) FROM attachment WHERE target='" + page +
                   "' AND filename='" + name + "'") + "").strip() != "0"


def att(page: str, path: Path) -> str:
    # Attaching is not idempotent in fossil: a second "attachment add" for the same file adds a
    # second row. They share one blob so it costs no space, but the page grows a line per run,
    # which is noise - so ask first.
    if not path.is_file():
        return ""
    if not attached(page, path.name):
        fossil("attachment", "add", page, str(path))
    return path.name


def img(page: str, name: str) -> str:
    # Markdown's ![alt](url) drops query strings, and the query is how a page attachment is named,
    # so renders are embedded with an <img> tag inside the markdown.
    return f'<img src="/attachimage/{name}?page={page}&amp;file={name}" width="440" alt="{esc(name)}">'


def verdict(ok: bool, why: str, metric: str) -> str:
    """Three states, because a question we chose not to answer is not a question we failed."""
    return "**PASS**" if ok else ("*dropped*" if metric == "dropped" else "not met")


def block(row: dict, page: str, ev: list[dict]) -> list[str]:
    ok, why = EVALUATORS[row["metric"]](ev, row)
    out = [f'### {row["id"]} - {esc(row["question"])}', "",
           f'threshold: {esc(row["threshold"])}  ',
           f'work: [ticket {row["ticket"][:10]}](/tktview/{row["ticket"]}) '
           f'(arm {row["arm_prefix"]})  ',
           f'evaluator: {row["metric"]}, needs {row["need"]} evidence row(s)  ',
           f'**{verdict(ok, why, row["metric"])}:** {esc(why)}', ""]
    for r in ev:
        name = att(page, Path(r["output"])) if r.get("output") else ""
        vram = (f"{float(r['peak_vram_mb']) / 1024:.1f} GB" if r.get("peak_vram_mb") else "-")
        out += ["---", "",
                f"**page {r['page']} panel {r['panel']}, seed {r['seed']}** - "
                f"{r['width']}x{r['height']} px, {r['seconds']} s, {vram}", "",
                "| field | value |", "|---|---|",
                f"| arm | {cell(r['arm'])} |",
                f"| accuracy | {cell(r.get('accuracy') or '-')} |",
                f"| lettering form | {cell(r.get('lettering_form') or '-')} |",
                f"| cap height mm | {cell(r.get('cap_height_mm') or '-')} |",
                f"| reads clean | {cell('yes' if not layout_faults(r) else ', '.join(layout_faults(r)))} |",
                f"| form colour | {cell(r.get('form_colour') or '-')} |",
                ""]
        if name:
            out += [f"[{name}](/attachdownload/{name}?page={page}&file={name})", "", img(page, name), ""]
    if not ev:
        out += ["_no evidence rendered for this question yet_", ""]
    return out


def build_body(page: str, reqs: list[dict], renders: list[dict]) -> str:
    out = ["# Requirement to evidence - traceability matrix", "",
           f"Living document for [ticket {REQUIREMENT[:10]}](/tktview/{REQUIREMENT}). Generated whole "
           f"by [studies/sensenova/publish.py](/file?name=studies/sensenova/publish.py) from "
           f"[traceability.csv](/file?name=studies/sensenova/traceability.csv) (requirement side) "
           f"and [measurement.csv](/file?name=studies/sensenova/results/measurement.csv) (evidence "
           f"side). Re-run it to update; do not hand-edit this page.", "",
           "| R | Question | Threshold | Work | Evidence | Measured |", "|---|---|---|---|---|---|"]
    for row in reqs:
        ev = evidence_for(row, renders)
        ok, why = EVALUATORS[row["metric"]](ev, row)
        enough = len(ev) >= int(row["need"])
        out.append(f"| [{row['id']}](#{row['id'].lower()}) | {cell(row['question'])} | "
                   f"{cell(row['threshold'])} | [ticket {row['ticket'][:10]}](/tktview/{row['ticket']}) | "
                   f"{len(ev)} of {row['need']}{' collected' if enough else ' - **short**'} | "
                   f"{verdict(ok, why, row['metric'])}: {cell(why)} |")
    out += ["", "## Evidence, by question", ""]
    for row in reqs:
        out += block(row, page, evidence_for(row, renders))
    claimed = {id(r) for row in reqs for r in evidence_for(row, renders)}
    stray = [r for r in renders if id(r) not in claimed]
    out += ["## Files behind this page", "",
            "Attached to this page, so the measurement can be re-derived without a checkout:", ""]
    for src in (TRACE, MEASURES, Path(__file__)):
        out.append(f"- [{src.name}](/attachdownload/{src.name}?page={page}&file={src.name})")
    out += ["", "## How these numbers can mislead", "",
            "- *Does lettering cover a face* compares the OCR box with the face boxes in the issue manifest. The model places faces where it likes, so the box is the planned position, not the drawn one: a *yes* can be a false alarm and a *no* can hide a real collision. The editor's eye-read on the same render is the check against that.",
            "- A result computed from one seed is an existence proof, not a rate. The matrix says so on the row.",
            "- Legibility in millimetres uses the panel's own print size from the issue manifest, which is the size the page is laid out at. It used to divide pixels by the planner's 220 ppi pixel budget; at 268-425 ppi actual, that flattered every cap height by 1.2x-1.9x. A row with no print size still falls back to 220 ppi and is called out here.",
            "- The model's output is stochastic. Everything here is unproofed: same command, different machine, different result.", ""]
    out += ["## Evidence not mapped to any question", ""]
    out += ([f"- page {r['page']} panel {r['panel']} arm {r['arm']} - add a traceability.csv row "
             f"for it" for r in stray] or ["- none - every artifact answers a question"])
    return "\n".join(out) + "\n"


def main() -> None:
    if not TRACE.exists() or not MEASURES.exists():
        sys.exit("need both traceability.csv and results/measurement.csv")
    reqs = list(csv.DictReader(TRACE.open(encoding="utf-8")))
    rows = list(csv.DictReader(MEASURES.open(encoding="utf-8")))
    renders = [r for r in rows if r["arm"] != "LOAD"]
    page = slug()
    # create first (attachments need a page to belong to), then build (which attaches), then commit
    if not page_exists(page):
        print(wiki("create", page, "Creating; publish.py rewrites this page whole.\n"))
    # The page's own inputs ride along as attachments, so the numbers, the mapping and the
    # generator that produced this page can be downloaded from the page itself.
    for src in (TRACE, MEASURES, Path(__file__)):
        att(page, src)
    print(wiki("commit", page, build_body(page, reqs, renders)))
    print(f"page {page} - {len(reqs)} requirements, {len(renders)} artifacts")
    print("url  /wiki/" + page)


if __name__ == "__main__":
    main()
