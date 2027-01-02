import os
os.environ['DIFFSYNTH_DOWNLOAD_SOURCE'] = "HuggingFace"
#os.environ["DIFFSYNTH_SKIP_DOWNLOAD"] = "True"
from diffsynth.pipelines.flux2_image import Flux2ImagePipeline, ModelConfig
import torch
from diffsynth.core.quant import QuantizeConfig
from PIL import Image
WIDTH=832
HEIGHT=480
SEED=42

def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('-P', '--prompt', type=str, default='A beautiful young woman ordering coffee from a barista at an italian cafe in Milan', required=False)
    parser.add_argument('-O', '--output', type=str, default='image')
    parser.add_argument('-I', '--images', action='append', default=[], help='Input images')
    parser.add_argument('-W', '--width', type=int, default=WIDTH)
    parser.add_argument('-H', '--height', type=int, default=HEIGHT)
    parser.add_argument('-E', '--seed', type=int, default=SEED)
    parser.add_argument('-x', '--ext', type=str, default='jpg', help='Output extension; the media server passes png')
    args = parser.parse_args()
    prompt=args.prompt
    output=args.output

    edit_images = []

    for item in args.images:
        if isinstance(item, Image.Image):
            # Already a PIL image → use directly
            edit_images.append(item.convert("RGB"))
        elif isinstance(item, str):
            # File path → load it
            edit_images.append(Image.open(item).convert("RGB"))
        else:
            raise TypeError(f"Unsupported image type: {type(item)}")

    vram_config = {
        "offload_dtype": torch.bfloat16,
        "offload_device": "cpu",
        "onload_dtype": torch.bfloat16,
        "onload_device": "cpu",
        "preparing_dtype": torch.bfloat16,
        "preparing_device": "cpu",
        "computation_dtype": torch.bfloat16,
        "computation_device": "cuda",
        "quantize": QuantizeConfig(method="entropack_lossy_quant_int8_raw"),
    }
    pipe = Flux2ImagePipeline.from_pretrained(
        torch_dtype=torch.bfloat16,
        device="cuda",
        model_configs=[
            ModelConfig(model_id="black-forest-labs/FLUX.2-klein-4B", origin_file_pattern="text_encoder/*.safetensors", **vram_config),
            ModelConfig(model_id="black-forest-labs/FLUX.2-klein-4B", origin_file_pattern="transformer/*.safetensors", **vram_config),
            ModelConfig(model_id="black-forest-labs/FLUX.2-klein-4B", origin_file_pattern="vae/diffusion_pytorch_model.safetensors"),
        ],
        tokenizer_config=ModelConfig(model_id="black-forest-labs/FLUX.2-klein-4B", origin_file_pattern="tokenizer/"),
        vram_limit=12,
    )

    if len(edit_images):
        image = pipe(prompt=prompt, edit_image=edit_images, seed=args.seed, rand_device="cuda", width=args.width, height=args.height, num_inference_steps=8)
    else:
        image = pipe(prompt=prompt, seed=args.seed, rand_device="cuda", width=args.width, height=args.height, num_inference_steps=8)
    import os  # PNG is lossless at any level, so the level only buys write speed; 0 stores pixels
    kw = {"compress_level": int(os.environ.get("COMIC_PNG_COMPRESS", "6"))} if args.ext.lower() == "png" else {}
    image.save(f"{output}.{args.ext}", **kw)

if __name__ == '__main__':
    main()