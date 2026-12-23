"""루틴 규칙·통념 파일 로더 (ADR-045).

출처 URL이 없거나 `[확인필요]`가 남은 항목이 하나라도 있으면 파일 전체를 거부한다. 일부만 건너뛰면
빠진 규칙이 "해당 없음"으로 보이기 때문이다. 우회 옵션은 만들지 않는다.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, model_validator

from flipfact.personalize.wardrobe import ProductType
from flipfact.rag.knowledge import NEEDS_CHECK_PATTERN


class RuleLoadError(ValueError):
    """규칙·통념 파일이 규칙을 어겼다."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Member(_Strict):
    name: str = Field(min_length=1)  # 식약처 성분 사전의 표준명
    source_url: HttpUrl  # 이 성분이 이 묶음에 든다는 출처


class IngredientGroup(_Strict):
    id: str
    members: list[Member] = Field(min_length=1)


class Side(_Strict):
    """규칙의 한쪽. 성분 묶음의 성분이 들었거나 제품 유형이 같으면 해당한다."""

    groups: list[str] = []
    product_types: list[ProductType] = []
    excluded_types: list[ProductType] = []

    @model_validator(mode="after")
    def _not_empty(self) -> Side:
        if not (self.groups or self.product_types):
            raise ValueError("groups와 product_types가 모두 비었다")
        return self


class RoutineRule(_Strict):
    id: str
    strength: Literal["prohibit", "caution"]  # 원문 표현(금지/주의). 심각도 등급은 두지 않는다
    trigger: Side
    partner: Side | None = None  # None이면 trigger만으로 안내한다
    same_product: bool = False  # 한 제품이 양쪽에 해당해도 안내한다
    companion_types: list[ProductType] = []  # 문구가 함께 쓰라고 한 제품 유형
    condition_note: str | None = None  # 성분표로 판단할 수 없는 조건. 있으면 "해당할 수 있음"
    summary: str = Field(min_length=1)  # 우리 말 요약. 원문을 길게 옮기지 않는다
    source_url: HttpUrl
    source_title: str = Field(min_length=1)
    accessed: date
    evidence_locator: str = Field(min_length=1)


class RuleSet(_Strict):
    groups: list[IngredientGroup]
    rules: list[RoutineRule] = Field(min_length=1)

    def members(self, group_id: str) -> list[str]:
        return [m.name for g in self.groups if g.id == group_id for m in g.members]

    @model_validator(mode="after")
    def _consistent(self) -> RuleSet:
        _unique([g.id for g in self.groups])
        _unique([r.id for r in self.rules])
        sides = [s for r in self.rules for s in (r.trigger, r.partner) if s is not None]
        _known((g for s in sides for g in s.groups), {g.id for g in self.groups})
        return self


class SearchedSource(_Strict):
    title: str = Field(min_length=1)
    url: HttpUrl | None = None
    how: str = Field(min_length=1)  # 어떻게 확인했는지(원문 확인, 웹 검색만 등)


class Myth(_Strict):
    id: str
    groups: list[str] = Field(min_length=1, max_length=2)
    claim: str = Field(min_length=1)
    checked_on: date
    searched: list[SearchedSource] = Field(min_length=1)


class _MythFile(_Strict):
    myths: list[Myth] = Field(min_length=1)


def _unique(ids: list[str]) -> None:
    repeated = [i for i, n in Counter(ids).items() if n > 1]
    if repeated:
        raise ValueError(f"id 중복: {repeated}")


def _known(used, known: set[str]) -> None:  # type: ignore[no-untyped-def]
    unknown = sorted(set(used) - known)
    if unknown:
        raise ValueError(f"없는 성분 묶음: {unknown}")


def unreviewed_lines(path: Path) -> list[tuple[int, str]]:
    """`[확인필요]`가 남은 줄. 보고용(lint)이며 로딩과 무관하다."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [
        (n, line.strip()) for n, line in enumerate(lines, 1) if NEEDS_CHECK_PATTERN.search(line)
    ]


def _read(path: Path) -> object:
    try:
        if unreviewed_lines(path):
            raise RuleLoadError(f"{path.name}: [확인필요]가 남아 있다")
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        raise RuleLoadError(f"{path.name}: 읽을 수 없다 ({type(error).__name__})") from error


def load_rules(path: Path) -> RuleSet:
    try:
        return RuleSet.model_validate(_read(path))
    except ValidationError as error:
        raise RuleLoadError(f"{path.name}: {error}") from error


def load_myths(path: Path, known_groups: set[str]) -> list[Myth]:
    try:
        myths = _MythFile.model_validate(_read(path)).myths
        _unique([m.id for m in myths])
        _known((g for m in myths for g in m.groups), known_groups)
    except RuleLoadError:
        raise
    except ValueError as error:
        raise RuleLoadError(f"{path.name}: {error}") from error
    return myths
