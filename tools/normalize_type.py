"""Bring every reading-type element in the issue to the house size.

The renderer already refuses to set dialogue, thought or narrator type *above* the house ceiling, but
it will happily draw a page where one bubble was authored at 5.5 pt and the next at 9 pt - different
sizes on one page read as a typesetting mistake, not as emphasis. This rewrites those authored sizes
to the house size so the whole issue reads in one voice, and drops any stale ``used_font_size`` so the
next render re-decides how far it needs to step down.

Display lettering (a shout or sound effect naming its own face, cover mastheads) is left alone.

Usage::

    .\\.venv\\Scripts\\python.exe tools\\normalize_type.py [comic_manifest.json] [pt]
"""
import json
import sys

sys.path.insert(0, __import__("os").path.dirname(__file__))
import comic_shapes as shapes

READING = shapes.READING_STYLES


def normalize(manifest_path: str, pt: float = shapes.TYPE_CEILING) -> list:
    m = json.load(open(manifest_path, encoding="utf-8"))
    changed = []
    for pno, page in sorted(m.get("pages", {}).items(), key=lambda kv: int(kv[0])):
        for k, panel in sorted(page.get("panels", {}).items(), key=lambda kv: int(kv[0])):
            for e in panel.get("elements", []) + page.get("page_elements", []):
                if str(e.get("style", "speech")) not in READING:
                    continue
                if e.get("font") or e.get("font_path"):  # display lettering keeps its own size
                    continue
                was = e.get("font_size")
                if e.get("used_font_size") is not None:
                    del e["used_font_size"]
                if was != pt:
                    changed.append((pno, k, str(e.get("style", "speech")), was, pt))
                    e["font_size"] = pt
    json.dump(m, open(manifest_path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    return changed


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "comic_manifest.json"
    target = float(sys.argv[2]) if len(sys.argv) > 2 else shapes.TYPE_CEILING
    for pno, k, style, was, now in normalize(path, target):
        print(f"page {pno} panel {k}: {style} {was} -> {now}")
    print(f"normalized {path} to {target} pt reading type")
