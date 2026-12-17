"""OCR 조건 실행: 입력 손질, 같은 입력 재사용, 이어서 실행, 실패 기록."""

from PIL import Image

from flipfact import config
from flipfact.clients.llm import LLMTruncatedError
from flipfact.eval.ocr_runs import CONDITIONS, Prediction, prepare, run_condition
from flipfact.ocr.base import OcrEngine, OcrOutput


class Recording(OcrEngine):
    name = "recording"

    def __init__(self, error: Exception | None = None) -> None:
        self.sizes: list[tuple[int, int]] = []
        self.error = error

    def read(self, image: Image.Image) -> OcrOutput:
        self.sizes.append(image.size)
        if self.error:
            raise self.error
        return OcrOutput(text="A, B", latency_seconds=2.0)


def _image(width: int, height: int):
    return lambda: Image.new("RGB", (width, height), "white")


def _run(name, images, engine, *, existing=(), reusable=(), spent=lambda: 0.0):
    saved: list[Prediction] = []
    run_condition(CONDITIONS[name], images, lambda _: engine, existing=existing,
                  reusable=reusable, save=saved.append, spent=spent)  # fmt: skip
    return saved


def test_size_conditions_change_only_images_over_the_limit() -> None:
    limit = config.OCR_VISION_MAX_EDGE_PX

    assert max(prepare(_image(4000, 1000)(), CONDITIONS["b"]).size) == limit
    assert max(prepare(_image(4000, 1000)(), CONDITIONS["b-original"]).size) == 4000


def test_an_identical_input_is_not_sent_twice() -> None:
    images = [("small", _image(100, 50)), ("big", _image(4000, 100))]
    first = _run("b", images, Recording())
    engine = Recording()

    second = _run("b-original", images, engine, reusable=first)

    assert engine.sizes == [(4000, 100)]
    reused = {p.image_id: p.reused_from for p in second}
    assert reused == {"small": "b", "big": None}
    assert {p.condition for p in second} == {"b-original"}


def test_finished_images_are_skipped_when_a_run_is_resumed() -> None:
    images = [("one", _image(10, 10)), ("two", _image(20, 10))]
    done = _run("a", images[:1], Recording())
    engine = Recording()

    _run("a", images, engine, existing=done)

    assert engine.sizes == [(20, 10)]


def test_a_truncated_answer_is_saved_as_a_failure_with_its_cost() -> None:
    meter = iter([0.0, 0.25])

    [saved] = _run("b", [("one", _image(10, 10))], Recording(LLMTruncatedError("cut")),
                   spent=lambda: next(meter))  # fmt: skip

    assert (saved.text, saved.error, saved.cost_usd) == ("", "LLMTruncatedError", 0.25)
