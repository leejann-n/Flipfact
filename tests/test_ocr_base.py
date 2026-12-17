"""`ocr/`에는 전처리와 인터페이스만 둔다 (CLAUDE.md)."""

import ast
import io
from pathlib import Path

from PIL import Image

from flipfact.ocr.base import OcrOutput
from flipfact.ocr.preprocess import limit_long_edge, load_image, to_jpeg_bytes

EXTERNAL = {"rapidocr", "onnxruntime", "cv2", "anthropic", "openai", "httpx", "requests", "urllib"}


def test_ocr_package_imports_no_external_call_libraries() -> None:
    imported: set[str] = set()
    for path in Path("src/flipfact/ocr").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])

    assert not imported & EXTERNAL


def test_load_image_applies_the_exif_rotation(tmp_path: Path) -> None:
    image = Image.new("RGB", (40, 20), "white")
    exif = image.getexif()
    exif[0x0112] = 6  # 시계 방향 90도로 돌려 보여야 한다
    path = tmp_path / "rotated.jpg"
    image.save(path, exif=exif)

    loaded = load_image(path)

    assert (loaded.size, loaded.mode) == ((20, 40), "RGB")


def test_limit_long_edge_only_shrinks() -> None:
    image = Image.new("RGB", (400, 100))

    assert limit_long_edge(image, 200).size == (200, 50)
    assert limit_long_edge(image, 1000).size == (400, 100)


def test_to_jpeg_bytes_round_trips() -> None:
    data = to_jpeg_bytes(Image.new("RGB", (30, 10), "white"), quality=90)

    assert Image.open(io.BytesIO(data)).format == "JPEG"


def test_output_defaults_to_no_llm_usage() -> None:
    assert OcrOutput(text="a", latency_seconds=0.1).usage == ()
