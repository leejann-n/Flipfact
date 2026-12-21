"""사진 입력용 OCR 엔진 조립 테스트: 채택한 방식(ADR-033)대로 만들어지는지만 본다."""

from PIL import Image

from flipfact import config
from flipfact.agent.factory import photo_ocr_engine
from flipfact.agent.prompts import load_prompt
from flipfact.clients.vision_llm import FakeVision


def test_photo_engine_sends_the_adopted_prompt_with_the_long_edge_limited() -> None:
    vision = FakeVision(["전성분: 정제수, 글리세린"])
    engine = photo_ocr_engine(vision)

    out = engine.read(Image.new("RGB", (4000, 3000), "white"))

    assert out.text == "전성분: 정제수, 글리세린"
    assert vision.calls[0].prompt == load_prompt(config.OCR_PHOTO_PROMPT)
    assert max(vision.calls[0].size) == config.OCR_VISION_MAX_EDGE_PX


def test_small_photos_are_not_enlarged() -> None:
    vision = FakeVision(["정제수"])

    photo_ocr_engine(vision).read(Image.new("RGB", (800, 600), "white"))

    assert vision.calls[0].size == (800, 600)
