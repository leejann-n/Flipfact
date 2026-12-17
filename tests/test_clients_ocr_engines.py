"""OCR 후보 세 가지(로컬 OCR, 비전 LLM, OCR+LLM 후처리). 전부 가짜 객체로 검증한다."""

from types import SimpleNamespace

from PIL import Image

from flipfact import config
from flipfact.agent.prompts import load_prompt
from flipfact.clients.llm import FakeLLM
from flipfact.clients.ocr_llm import PostprocessOcrEngine, VisionOcrEngine
from flipfact.clients.ocr_rapidocr import RapidOcrEngine
from flipfact.clients.vision_llm import FakeVision
from flipfact.ocr.base import OcrEngine, OcrOutput


class FixedOcr(OcrEngine):
    name = "fixed"

    def __init__(self, text: str) -> None:
        self.text = text

    def read(self, image: Image.Image) -> OcrOutput:
        return OcrOutput(text=self.text, latency_seconds=2.0)


IMAGE = Image.new("RGB", (4000, 1000), "white")


def test_rapidocr_joins_detected_lines() -> None:
    engine = RapidOcrEngine(engine=lambda image: SimpleNamespace(txts=("정제수,", "글리세린")))

    output = engine.read(IMAGE)

    assert output.text == "정제수,\n글리세린"
    assert output.usage == () and output.latency_seconds >= 0


def test_rapidocr_returns_empty_text_when_nothing_is_detected() -> None:
    engine = RapidOcrEngine(engine=lambda image: SimpleNamespace(txts=None))

    assert engine.read(IMAGE).text == ""


def test_vision_engine_shrinks_the_image_and_reports_usage() -> None:
    client = FakeVision(["Aqua"])
    engine = VisionOcrEngine(client, "읽어라")

    output = engine.read(IMAGE)

    assert output.text == "Aqua" and len(output.usage) == 1
    assert client.calls[0].size == (2576, 644)
    assert engine.name == "vision:fake"


def test_postprocess_engine_sends_the_ocr_text_and_adds_latency() -> None:
    llm = FakeLLM(["정제수, 글리세린"])
    engine = PostprocessOcrEngine(FixedOcr("정재수, 글리세린"), llm, "고쳐라")

    output = engine.read(IMAGE)

    assert output.text == "정제수, 글리세린"
    assert [m.role for m in llm.calls[0].messages] == ["system", "user"]
    assert llm.calls[0].messages[1].content == "정재수, 글리세린"
    assert output.latency_seconds >= 2.0 and len(output.usage) == 1


def test_postprocess_engine_skips_the_llm_when_ocr_found_nothing() -> None:
    llm = FakeLLM()

    output = PostprocessOcrEngine(FixedOcr("  "), llm, "고쳐라").read(IMAGE)

    assert output.text == "  " and llm.calls == []


def test_prompts_exist() -> None:
    for name in ("ocr_transcribe_v1", "ocr_transcribe_en_v1", "ocr_postprocess_v1"):
        assert load_prompt(name).strip()


def test_rapidocr_is_built_with_the_configured_model_and_orientation_classifier(
    monkeypatch,
) -> None:
    import rapidocr

    seen: dict = {}
    monkeypatch.setattr(rapidocr, "RapidOCR", lambda params: seen.update(params))
    monkeypatch.setattr(config, "OCR_RAPIDOCR_USE_CLS", False)

    RapidOcrEngine()

    assert seen["Global.use_cls"] is False
    assert seen["Rec.lang_type"].value == "korean"


def test_rapidocr_lines_return_axis_aligned_boxes() -> None:
    quad = [[10.4, 5.0], [50.0, 7.0], [49.0, 20.6], [9.0, 18.0]]
    engine = RapidOcrEngine(engine=lambda image: SimpleNamespace(boxes=[quad], txts=("정제수",)))

    assert engine.lines(IMAGE) == [((9, 5, 50, 21), "정제수")]


def test_vision_engine_can_send_the_original_size() -> None:
    client = FakeVision(["a"])

    VisionOcrEngine(client, "p", max_edge=None).read(Image.new("RGB", (3000, 100), "white"))

    assert client.calls[0].size == (3000, 100)
