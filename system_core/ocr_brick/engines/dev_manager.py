"""Dev Manager Local AI. Direct loopback, no proxy, redirects, credentials or cloud fallback."""
from __future__ import annotations

import base64
import http.client
import io
import json
from pathlib import Path
from PIL import Image, ImageOps

from .base import OcrResult

HOST = "127.0.0.1"
DEFAULT_PORT = 8081
LIMIT = 8 * 1024 * 1024


def _call(port, path, body=None):
    if not 1024 <= int(port) <= 65535:
        raise ValueError("Dev Manager port must be 1024..65535")
    con = http.client.HTTPConnection(HOST, int(port), timeout=5 if body is None else 300)
    try:
        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        con.request("GET" if body is None else "POST", path, payload, {"Content-Type": "application/json"})
        response = con.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Local Vision HTTP {response.status}. Check the model, Vision and context in Dev Manager.")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise RuntimeError("Local Vision response too large")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError("Invalid Local Vision response")
        return result
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise RuntimeError(f"Dev Manager unavailable on {HOST}:{port}. Start Local AI > Servers with Vision enabled.") from exc
    finally:
        con.close()


def connect(port=DEFAULT_PORT):
    port = int(port)
    models = _call(port, "/v1/models").get("data")
    if not isinstance(models, list) or len(models) != 1 or not isinstance(models[0], dict):
        raise RuntimeError("Start exactly one Vision model on the chosen Dev Manager port.")
    name = models[0].get("id")
    if not isinstance(name, str) or not name.strip() or len(name) > 256 or not name.isprintable():
        raise RuntimeError("Dev Manager did not return a valid model ID")
    return {"port": port, "model": name, "max_side": 1800}


def _image_url(path, max_side):
    with Image.open(path) as src:
        image = ImageOps.exif_transpose(src).convert("RGB")
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        image.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class DevManagerVisionAdapter:
    kind = "vision"

    def __init__(self):
        self.last_usage = {}

    def recognize(self, clean_png_path: str, params: dict) -> OcrResult:
        active = connect(params.get("port", DEFAULT_PORT))
        model = active["model"]
        if params.get("model", model) != model:
            raise RuntimeError("The active Dev Manager model changed during OCR. Restart the job.")
        url = _image_url(Path(clean_png_path), active["max_side"])
        prompt = params.get("prompt") or "Transcribe the page accurately. Keep tables, numbers and empty cells."
        request = {
            "model": model, "stream": False, "temperature": 0, "max_tokens": 4096,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": prompt}
            ]}],
        }
        if model.endswith("-basalt"):
            request["reasoning_effort"] = "none"
        answer = _call(active["port"], "/v1/chat/completions", request)
        choices = answer.get("choices") or []
        if not choices or choices[0].get("finish_reason") != "stop":
            raise RuntimeError("Incomplete Local Vision response. Check context and Vision settings.")
        text = choices[0].get("message", {}).get("content")
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError("Empty Local Vision response")
        usage = answer.get("usage") or {}
        self.last_usage = {k: v for k, v in usage.items() if k in ("prompt_tokens", "completion_tokens", "total_tokens") and isinstance(v, int)}
        self.last_usage["cost_usd_estimate"] = 0.0
        return OcrResult(kind="vision", text=text.strip(), words=[], may_rewrite=True, engine=f"dev_manager:{model}")
