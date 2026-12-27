"""Ask the local vision model about image files: what is in them, and what they say.

    python utils/vision_inspect.py files/tmp/sens_feas/A1_p03_panel_02_s42.png
    python utils/vision_inspect.py a.png b.png -q "Which bubble's tail reaches the speaker?" --long-side 1400

Same endpoint the orchestrator's inspect_image tool uses, so the answer comes from the model the
pipeline already trusts, without needing the MCP server running. Images are JPEG-encoded and sent
as data URLs; --long-side controls how much detail survives, and reading small lettering wants
more than the 768 px the orchestrator thumbnails to.
"""

import argparse
import base64
import io
import json
import os
import urllib.error
import urllib.request

from PIL import Image

API_BASE = os.environ.get("VLM_API_BASE", "http://192.168.1.178:8000/v1")
MODEL_ID = os.environ.get("VLM_MODEL", "qwen")
API_KEY = os.environ.get("VLM_API_KEY", "EMPTY")

DEFAULT_Q = ("Describe this image the way a comic editor would: the subject, the action, the "
             "camera, and every piece of text you can read, quoted exactly and located by where "
             "it sits in the frame. Call out anything wrong with the lettering or the drawing.")


def data_url(path, long_side):
    with Image.open(path) as im:
        im = im.convert("RGB")
        if max(im.size) > long_side:
            k = long_side / float(max(im.size))
            im = im.resize((int(round(im.width * k)), int(round(im.height * k))), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def ask(images, question, long_side=1024, max_tokens=1200, retries=1):
    content = [{"type": "text", "text": question}]
    for p in images:
        content.append({"type": "image_url", "image_url": {"url": data_url(p, long_side)}})
    body = json.dumps({
        "model": MODEL_ID,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": max_tokens,
        "temperature": 0.1,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode()
    os.environ.setdefault("NO_PROXY", "*")
    req = urllib.request.Request(API_BASE.rstrip("/") + "/chat/completions", data=body,
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + API_KEY})
    last = None
    for _ in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                payload = json.loads(r.read().decode())
            return payload["choices"][0]["message"]["content"]
        except Exception as exc:  # noqa: BLE001 - a flaky LAN server should be retried, not crash the study
            last = exc
    return "ERROR %s: %s" % (type(last).__name__, last)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+", help="image file(s); several are compared in one answer")
    ap.add_argument("-q", "--question", default=DEFAULT_Q)
    ap.add_argument("--long-side", type=int, default=1024, help="longest edge sent, px (small text wants 1400+)")
    ap.add_argument("--max-tokens", type=int, default=1200)
    a = ap.parse_args()
    missing = [p for p in a.images if not os.path.isfile(p)]
    if missing:
        raise SystemExit("no such file(s): " + ", ".join(missing))
    print(ask(a.images, a.question, a.long_side, a.max_tokens))


if __name__ == "__main__":
    main()
