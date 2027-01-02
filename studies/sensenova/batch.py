"""Render a batch of jobs in ONE process - ticket 1a78f86122.

    python studies/sensenova/batch.py files/tmp/sens_feas/jobs_A1t.jsonl

One CLI call to utils/sensenova.py cost 1014 s for a 416x672 panel and almost none of it was
sampling: the 8B MoT is read as ~37GB of BF16 shards and int8-quantised on a CPU before the first
step. Two dozen renders are only affordable if the load happens once, which is what this does; the
load is timed into its own CSV row because that split IS the finding about whether the one-shot
CLI can be the delivery shape at all.

Jobs come from sens_probe.py --emit-jobs so the prompt stays built from the manifest. A job whose
output already exists is skipped, so an interrupted batch resumes itself.
"""
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "utils"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import probe as P  # noqa: E402  shares the CSV schema


class Peak(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop = False
        self.peak = 0

    def run(self):
        import subprocess
        while not self.stop:
            try:
                o = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                   capture_output=True, text=True, timeout=5).stdout
            except Exception:
                return
            for line in o.splitlines():
                if line.strip().isdigit():
                    self.peak = max(self.peak, int(line.strip()))
            time.sleep(0.4)


def main():
    import torch
    from PIL import Image
    from diffsynth.pipelines.sensenova_u1_image import SenseNovaU1ImagePipeline, ModelConfig
    from diffsynth.core.quant import QuantizeConfig

    jobs = [json.loads(l) for l in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if l.strip()]
    todo = [j for j in jobs if not Path(j["output"]).exists()]
    print("%d job(s), %d already rendered" % (len(jobs), len(jobs) - len(todo)), flush=True)
    if not todo:
        return

    t0 = time.time()
    vram_config = {
        "offload_dtype": torch.bfloat16, "offload_device": "cpu",
        "onload_dtype": torch.bfloat16, "onload_device": "cpu",
        "preparing_dtype": torch.bfloat16, "preparing_device": "cpu",
        "computation_dtype": torch.bfloat16, "computation_device": "cuda",
        "quantize": QuantizeConfig(method="entropack_lossy_quant_int8_raw"),
    }
    pipe = SenseNovaU1ImagePipeline.from_pretrained(
        torch_dtype=torch.bfloat16, device="cuda",
        model_configs=[ModelConfig(model_id="SenseNova/SenseNova-U1.6-8B-MoT",
                                   origin_file_pattern="model*.safetensors", **vram_config)],
        tokenizer_config=ModelConfig(model_id="SenseNova/SenseNova-U1.6-8B-MoT", origin_file_pattern="./"),
        vram_limit=torch.cuda.mem_get_info("cuda")[1] / (1024 ** 3) - 0.5)
    pipe.load_lora(pipe.dit, ModelConfig(model_id="SenseNova/SenseNova-U1.6-8B-MoT-LoRAs",
                                        origin_file_pattern="SenseNova-U1.6-8B-MoT-LoRA-8step-v1.0.safetensors")) \
        if "--no-lora" not in sys.argv else print("LoRA skipped: base model only", flush=True)
    load_s = time.time() - t0
    P.append_row({"arm": "LOAD", "page": 0, "panel": 0, "seed": 0, "steps": 8,
                  "seconds": round(load_s, 1),
                  "notes": "load only, amortised over %d renders in one process" % len(jobs)})
    print("load %.1fs" % load_s, flush=True)

    for j in todo:
        refs = []
        for r in j.get("refs") or []:
            if Path(r).is_file():
                refs.append(Image.open(r).convert("RGB"))
            else:
                print("  missing reference %s" % r, flush=True)
        pk = Peak()
        pk.start()
        t = time.time()
        try:
            kw = dict(prompt=j["prompt"], seed=j["seed"], height=j["height"], width=j["width"],
                      num_inference_steps=j.get("steps", 8), cfg_scale=1.0, shift=3.0)
            if refs:
                kw["edit_image"] = refs
            img = pipe(**kw)
        except Exception as exc:  # noqa: BLE001 - one bad job must not end the batch
            pk.stop = True
            pk.join(timeout=2)
            P.append_row({"arm": j["arm"], "page": j["page"], "panel": j["panel"], "seed": j["seed"],
                          "width": j["width"], "height": j["height"], "steps": j.get("steps", 8),
                          "seconds": round(time.time() - t, 1), "authored_text": j.get("authored_text", ""),
                          "output": j["output"], "prompt": j["prompt"],
                          "notes": "FAILED " + type(exc).__name__ + ": " + str(exc)[:300]})
            print("FAIL %s p%s/%s s%s: %s" % (j["arm"], j["page"], j["panel"], j["seed"], exc), flush=True)
            continue
        dt = time.time() - t
        pk.stop = True
        pk.join(timeout=2)
        out = Path(j["output"])
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out)
        P.append_row({"arm": j["arm"], "page": j["page"], "panel": j["panel"],
                      "dialog": j.get("dialog", ""), "model": "sensenova-edit" if refs else "sensenova",
                      "steps": j.get("steps", 8), "seed": j["seed"],
                      "width": img.size[0], "height": img.size[1], "seconds": round(dt, 1),
                      "print_in": j.get("print_in", ""),
                      "peak_vram_mb": pk.peak, "authored_text": j.get("authored_text", ""),
                      "asked_forms": j.get("asked_forms", ""),
                      "output": str(out), "prompt": j["prompt"],
                      "notes": "batch of %d, load amortised" % len(jobs)})
        print("ok %s p%s panel %s s%s -> %s %dx%d %.1fs peak %d MB"
              % (j["arm"], j["page"], j["panel"], j["seed"], out.name, img.size[0], img.size[1], dt, pk.peak), flush=True)


if __name__ == "__main__":
    main()
