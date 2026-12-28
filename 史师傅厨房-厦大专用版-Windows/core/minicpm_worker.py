"""Private JSON-lines worker. Inputs and output stay on anonymous local pipes."""
import base64
import io
import json
import os
import sys

os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  HF_HUB_DISABLE_PROGRESS_BARS="1", TOKENIZERS_PARALLELISM="false")


class Recognizer:
    def __init__(self, path, mode):
        import torch

        self.mode = mode
        available = mode != "cpu" and torch.cuda.is_available()
        self.reason = ""
        if not available and mode != "cpu":
            self.reason = ("未检测到可用的 NVIDIA GPU，请检查显卡与驱动" if torch.version.cuda
                           else "当前使用 CPU 组件，可在设置中选择 NVIDIA CUDA 并测试")
            if mode == "cuda":
                raise RuntimeError(self.reason + "，已按设置停止，未改用 CPU。")
        self.device = "cuda" if available else "cpu"
        dtype = torch.float32
        if available:
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        torch.set_num_threads(min(6, os.cpu_count() or 1) if self.device == "cpu" else 1)
        from transformers import AutoProcessor, MiniCPMOcrForConditionalGeneration
        self.processor = AutoProcessor.from_pretrained(path, local_files_only=True)
        self.model, info = MiniCPMOcrForConditionalGeneration.from_pretrained(
            path, local_files_only=True, output_loading_info=True, attn_implementation="sdpa",
            dtype=dtype)
        if info.get("missing_keys") or info.get("mismatched_keys"):
            raise RuntimeError("模型权重不完整，请重新解压完整包")
        self.model.eval()
        try:
            self.model.to(self.device)
        except (RuntimeError, NotImplementedError, TypeError) as exc:
            if mode != "auto" or self.device != "cuda":
                raise
            self.reason = "GPU 加载失败：" + str(exc)[:120]
            self.use_cpu()
        content = [{"type": "image"}, {"type": "text", "text": "Text Recognition:"}]
        self.prompt = self.processor.apply_chat_template(
            [{"role": "user", "content": content}], tokenize=False,
            add_generation_prompt=True, enable_thinking=False)

    def use_cpu(self):
        import torch
        self.device = "cpu"
        self.model.to(device="cpu", dtype=torch.float32)
        torch.set_num_threads(min(6, os.cpu_count() or 1))

    def predict(self, image):
        import torch
        with torch.inference_mode():
            inputs = self.processor(text=self.prompt, images=[image], return_tensors="pt")
            inputs = inputs.to(device=self.device, dtype=self.model.dtype)
            out = self.model.generate(**inputs, do_sample=False, max_new_tokens=4096,
                                      no_repeat_ngram_size=100)[0, inputs.input_ids.shape[1]:]
            if not len(out) or out[-1].item() not in self.model.generation_config.eos_token_id:
                raise ValueError("本页输出未完整结束，请分区框选识别。")
            text = self.processor.batch_decode(out[None, :], skip_special_tokens=True)[0].strip()
            if not text:
                raise ValueError("MiniCPM 未识别出文字，原文未改动。")
            return text

    def read(self, image):
        try:
            return self.predict(image)
        except (RuntimeError, NotImplementedError, TypeError) as exc:
            if self.device != "cuda" or self.mode != "auto":
                raise
            self.reason = "GPU 推理失败：" + str(exc)[:120]
        self.use_cpu()
        return self.predict(image)


def decode_image(request):
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    if request.get("test"):
        image = Image.new("RGB", (480, 110), "white")
        ImageDraw.Draw(image).text((24, 20), "DocuLab 1962", font=ImageFont.load_default(size=50), fill="black")
        return image
    raw = base64.b64decode(request["image"], validate=True)
    if raw.startswith(b"%PDF"):
        raise ValueError("请在阅读页打开 PDF 后逐页识别，或在批处理中选择「逐页视觉识别」。")
    with Image.open(io.BytesIO(raw)) as source:
        if source.width * source.height > 48000000:
            raise ValueError("图像分辨率过大，请缩小后重试。")
        source.thumbnail((3000, 3000))
        image = ImageOps.exif_transpose(source)
        if "A" in image.getbands() or "transparency" in image.info:
            layer = image.convert("RGBA")
            image = Image.new("RGB", layer.size, "white")
            image.paste(layer, mask=layer.getchannel("A"))
        return image.convert("RGB")


def main():
    if len(sys.argv) > 3:
        sys.path.insert(0, sys.argv[3])
    output = sys.stdout
    sys.stdout = sys.stderr
    engine = None
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            image = decode_image(request)
            mode = request.get("mode", "auto")
            if engine is None or mode != engine.mode:
                engine = None
                engine = Recognizer(sys.argv[1], mode)
            text = engine.read(image)
            if request.get("test") and "1962" not in text:
                raise ValueError("本地测试图识别结果与预期不符。")
            result = {"text": text, "device": "GPU (NVIDIA CUDA)" if engine.device == "cuda" else "CPU", "reason": engine.reason}
        except Exception as exc:
            result = {"error": f"{type(exc).__name__} · {str(exc)[:400]}"}
        print(json.dumps(result), file=output, flush=True)


if __name__ == "__main__":
    main()
