"""화장대 모델과 JSON 내보내기·불러오기 (ADR-045)."""

import pytest

from flipfact import config
from flipfact.personalize.wardrobe import (
    Product,
    ProductType,
    Wardrobe,
    WardrobeError,
    export_wardrobe,
    import_wardrobe,
)
from flipfact.service.models import Profile


def product(pid: str = "p1", **kwargs) -> Product:  # type: ignore[no-untyped-def]
    base = {
        "id": pid,
        "name": "토너",
        "product_type": ProductType.LEAVE_ON_SKIN,
        "slots": ["am"],
        "ingredients": ["정제수", "글라이콜릭애씨드"],
    }
    return Product(**(base | kwargs))


@pytest.fixture
def sample() -> Wardrobe:
    return Wardrobe(
        profile=Profile(allergies=["리모넨"]), products=[product(), product("p2", reaction="ok")]
    )


def test_round_trip(sample: Wardrobe) -> None:
    assert import_wardrobe(export_wardrobe(sample).encode()) == sample


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"{",
        b"[]",
        b'{"schema_version": 2}',
        b"\xff\xfe",
        b" " * (config.WARDROBE_MAX_FILE_BYTES + 1),
        b"[" * 100_000,
    ],
)
def test_rejects_broken_file(data: bytes) -> None:
    with pytest.raises(WardrobeError):
        import_wardrobe(data)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(extra=1),
        lambda d: d["products"][0].update(ingredient_id="ing_x"),
        lambda d: d["profile"].update(password="x"),
        lambda d: d["products"][0].update(name="가" * 61),
        lambda d: d["products"][0].update(ingredients=["a"] * 151),
        lambda d: d["products"][0].update(ingredients=["a" * 101]),
        lambda d: d["products"][1].update(id="p1"),
        lambda d: d["profile"].update(allergies=["a"] * 11),
        lambda d: d.update(products=[dict(d["products"][0], id=f"x{i}") for i in range(31)]),
    ],
)
def test_rejects_invalid_content(sample: Wardrobe, change) -> None:  # type: ignore[no-untyped-def]
    import json

    data = json.loads(export_wardrobe(sample))
    change(data)
    with pytest.raises(WardrobeError):
        import_wardrobe(json.dumps(data).encode())


def test_error_message_does_not_echo_file(sample: Wardrobe) -> None:
    with pytest.raises(WardrobeError) as error:
        import_wardrobe(b'{"secret_allergy_name": 1}')
    assert "secret_allergy_name" not in str(error.value)


def test_largest_exportable_wardrobe_imports_back() -> None:
    """상한까지 채운 화장대를 내보낸 파일은 다시 불러올 수 있어야 한다."""
    names = ["가" * config.WARDROBE_MAX_INGREDIENT_CHARS] * config.WARDROBE_MAX_INGREDIENTS
    full = Wardrobe(
        products=[
            product(f"p{i}", name="가" * config.WARDROBE_MAX_NAME_CHARS, ingredients=names)
            for i in range(config.WARDROBE_MAX_PRODUCTS)
        ]
    )
    assert import_wardrobe(export_wardrobe(full).encode()) == full


def test_import_accepts_utf8_bom() -> None:
    """Windows 메모장이 저장한 파일에는 BOM이 붙는다."""
    saved = Wardrobe(products=[product("a")])
    assert import_wardrobe(export_wardrobe(saved).encode("utf-8-sig")) == saved
