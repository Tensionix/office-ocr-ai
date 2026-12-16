from pathlib import Path
from types import SimpleNamespace
import pytest
from PIL import Image

from system_core.core.manifest import load_manifest
from system_core.core import operation_model as forms
from system_core.providers.ocr_pricing import DEFAULT_MODEL, RATES, estimate, price
from system_core.providers.openai_provider import extract_usage, call_markdown_vision
from system_core.ocr_brick.engines import dev_manager as local
from system_core.services.office_service import DEFAULT_MODEL_OPTIONS


def test_defaults_and_legacy_models():
    m = load_manifest(Path(__file__).resolve().parents[1] / "config/tool_manifest.yaml")
    def params(op, values):
        return forms.build_parameters(forms.find_node(m, op), values, "input", "output")
    assert params("ocr_api_run", {})["openai_model"] == DEFAULT_MODEL == "gpt-6.1-terra"
    assert params("numeric_check_pass", {})["numeric_provider"] == "openai"
    assert params("ocr_local_run", {})["ocr_engine"] == "tesseract"
    assert params("ocr_local_run", {"ocr_engine": "dev_manager"})["dev_manager_port"] == 8081
    assert params("ocr_api_run", {"ocr_engine": "tesseract"})["ocr_engine"] == "chatgpt"
    assert set(RATES).issubset(DEFAULT_MODEL_OPTIONS["openai"])
    assert "gpt-4.1" in DEFAULT_MODEL_OPTIONS["openai"]


def test_pricing():
    usage = extract_usage(SimpleNamespace(usage={
        "input_tokens":12000, "output_tokens":500, "output_tokens_details":{"reasoning_tokens":400},
        "input_tokens_details":{"cached_tokens":4000,"cache_write_tokens":7000,
                               "cache_write_tokens_details":{"ttl_30m_tokens":6000,"ttl_12h_tokens":1000}}}))
    assert price(DEFAULT_MODEL, usage) == pytest.approx((1000+200+7500+2500+2500)/1e6)
    assert price("unknown", usage) is None
    assert price(DEFAULT_MODEL, usage, "priority") is None
    assert price(DEFAULT_MODEL, {}) is None
    assert price(DEFAULT_MODEL, dict(usage, cached_tokens=12000)) is None
    assert estimate(DEFAULT_MODEL, 5000, 3000) == .02125


def test_terra_payload(tmp_path):
    image = tmp_path / "page.png"
    Image.new("RGB",(20,20)).save(image)
    def create(**kw):
        assert kw["model"] == DEFAULT_MODEL and not kw["store"]
        assert kw["reasoning"]["effort"] == "medium"
        assert kw["input"][0]["content"][1]["detail"] == "original"
        return SimpleNamespace(service_tier="default", output_text="OCR", usage={"input_tokens":100, "output_tokens":20})
    result = call_markdown_vision(SimpleNamespace(responses=SimpleNamespace(create=create)), model=DEFAULT_MODEL,
        instructions="OCR", user_prompt="Read", image_paths=[str(image)], reasoning_effort="minimal",
        max_output_tokens=4096, timeout_sec=20, max_retries=1, service_tier="auto", use_idempotency=False,
        doc_hash="test", chunk_index=0)
    assert result[1]["cost_usd_estimate"] == .0002


def test_local_only(monkeypatch, tmp_path):
    path=tmp_path/"page.png"
    Image.new("RGB",(2,2)).save(path)
    calls=[]
    def mock(port, route, body=None):
        calls.append(route)
        if body is None:
            return {"data":[{"id":"qwen4-basalt"}]}
        assert body["model"]=="qwen4-basalt"
        assert body["messages"][0]["content"][0]["image_url"]["url"].startswith("data:image/png;base64,")
        return {"choices":[{"finish_reason":"length","message":{"content":"partial"}}]}
    monkeypatch.setattr(local,"_call",mock)
    adapter=local.DevManagerVisionAdapter()
    with pytest.raises(RuntimeError,match="changed"):
        adapter.recognize(str(path),{"model":"other"})
    assert calls == ["/v1/models"]
    with pytest.raises(RuntimeError,match="Incomplete"):
        adapter.recognize(str(path),local.connect())
    assert calls[-1]=="/v1/chat/completions"


def test_invalid_port_or_multiple_models(monkeypatch):
    with pytest.raises(ValueError):
        local.connect(99999)
    monkeypatch.setattr(local, "_call", lambda *a: {"data":[{"id":"a"},{"id":"b"}]})
    with pytest.raises(RuntimeError,match="exactly one"):
        local.connect()
