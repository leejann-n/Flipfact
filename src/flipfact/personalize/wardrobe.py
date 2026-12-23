"""화장대: 사용자가 등록한 제품과 프로필을 담는 JSON 문서 하나 (ADR-045).

서버는 저장하지 않는다. 파일에는 성분 **이름**만 담고 성분 ID는 담지 않는다. 불러온 뒤 다시
정규화해야 결과가 데이터 버전에 맞고, 파일로 ID를 주입할 수 없다.
"""

from __future__ import annotations

import codecs
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from flipfact import config
from flipfact.normalize.models import MatchResult
from flipfact.service.models import Profile


class ProductType(StrEnum):
    """사용자가 고른다. 성분으로 추측하지 않는다."""

    LEAVE_ON_SKIN = "leave_on_skin"
    RINSE_OFF_SKIN = "rinse_off_skin"
    SUNSCREEN = "sunscreen"
    ASTRINGENT = "astringent"
    PERFUME = "perfume"
    ANTIPERSPIRANT = "antiperspirant"
    DEODORANT = "deodorant"
    SOAP = "soap"
    DEPILATORY = "depilatory"
    DEPILATORY_WAX = "depilatory_wax"
    HAIR_DYE = "hair_dye"
    BLEACH = "bleach"
    PERM = "perm"
    STRAIGHTENER = "straightener"
    HAIR_OTHER = "hair_other"
    SCRUB = "scrub"
    OTHER = "other"


IngredientName = Annotated[
    str, Field(min_length=1, max_length=config.WARDROBE_MAX_INGREDIENT_CHARS)
]


class Product(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    name: str = Field(min_length=1, max_length=config.WARDROBE_MAX_NAME_CHARS)
    product_type: ProductType
    slots: list[Literal["am", "pm"]] = Field(default_factory=list)  # 비면 "가끔 사용"
    ingredients: list[IngredientName] = Field(max_length=config.WARDROBE_MAX_INGREDIENTS)
    reaction: Literal["trouble", "ok"] | None = None


class _StoredProfile(Profile):
    """파일에서 읽는 프로필. 모르는 키와 상한 초과를 거부한다."""

    model_config = ConfigDict(extra="forbid")

    allergies: list[Annotated[str, Field(max_length=config.SERVICE_MAX_ALLERGY_CHARS)]] = Field(
        default_factory=list, max_length=config.SERVICE_MAX_ALLERGIES
    )


class Wardrobe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    profile: Profile = Field(default_factory=Profile)
    products: list[Product] = Field(default_factory=list, max_length=config.WARDROBE_MAX_PRODUCTS)

    @field_validator("profile", mode="before")
    @classmethod
    def _strict_profile(cls, value: object) -> object:
        data = value.model_dump() if isinstance(value, Profile) else value
        return Profile(**_StoredProfile.model_validate(data).model_dump())

    @field_validator("products")
    @classmethod
    def _unique_ids(cls, products: list[Product]) -> list[Product]:
        if len({p.id for p in products}) != len(products):
            raise ValueError("제품 id가 겹친다")
        return products


class WardrobeError(Exception):
    """불러올 수 없는 파일. 메시지는 화면에 그대로 보이며 파일 내용을 싣지 않는다."""


def export_wardrobe(wardrobe: Wardrobe) -> str:
    return wardrobe.model_dump_json(indent=2)


def import_wardrobe(data: bytes) -> Wardrobe:
    if len(data) > config.WARDROBE_MAX_FILE_BYTES:
        raise WardrobeError("파일이 너무 큽니다.")
    try:
        # Windows 메모장이 붙이는 UTF-8 BOM은 떼고 읽는다
        return Wardrobe.model_validate_json(data.removeprefix(codecs.BOM_UTF8))
    except ValidationError:
        # from None: 검증 오류에는 파일 내용이 들어 있다
        raise WardrobeError(
            "화장대 파일을 읽을 수 없습니다. 이 화면에서 내보낸 파일인지 확인해 주세요."
        ) from None


@dataclass(frozen=True)
class Token:
    """제품의 성분 이름 하나와 정규화 결과."""

    text: str
    match: MatchResult


@dataclass(frozen=True)
class AnalyzedProduct:
    product: Product
    tokens: list[Token]
