"""성분 지식 문서 로더. (ADR-013)

지식 문서는 `data/raw/knowledge/<파일>.yaml` 한 파일이 성분 하나다. 모든 claim(주장 문장)은 출처를
가져야 한다. 아래 중 하나라도 어기면 **파일 전체가 아니라 로딩 전체를 거부**한다(일부만 건너뛰고
인덱싱하지 않는다). 에러 메시지에는 파일명과 항목 위치를 넣는다.

- `[확인필요]`가 남은 문장
- 출처 URL이 없거나 http(s) 형식이 아님
- 출처 제목·접근일·출처 안의 위치(evidence_locator)가 없음
- 정해진 섹션 이름이 아님, 알 수 없는 필드(오타 방지)
- 같은 성분 id가 두 파일에 있음

공식 출처가 없는 섹션은 비워 둔다. 비어 있는 것은 정상이며 "공식 근거 없음"이라는 뜻이다.
이 로더를 우회해 문장을 인덱스에 넣는 옵션은 만들지 않는다.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterable
from datetime import date
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError, field_validator

from flipfact.config import KNOWLEDGE_DIR, KNOWLEDGE_SECTIONS

NEEDS_CHECK_PATTERN = re.compile(r"\[\s*확인\s*필요\s*\]")
NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class KnowledgeError(ValueError):
    """지식 문서가 규칙을 어겼다. `problems`에 파일명과 항목이 들어 있다."""

    def __init__(self, problems: list["Problem"]) -> None:
        self.problems = problems
        lines = "\n".join(f"  - {p}" for p in problems)
        super().__init__(f"지식 문서 {len(problems)}건이 규칙을 어겼다:\n{lines}")


class Problem(BaseModel):
    file: str
    where: str  # 예: `definition[2]`, 파일 전체면 빈 문자열
    message: str

    def __str__(self) -> str:
        place = f"{self.file} {self.where}".strip()
        return f"{place}: {self.message}"


class Claim(BaseModel):
    """출처를 가진 주장 문장 하나."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: NonEmpty
    source_url: NonEmpty
    source_title: NonEmpty
    accessed: date
    evidence_locator: NonEmpty  # 출처 안의 위치. 예: `별표 2 기타 #35 사용한도 열`

    @field_validator("text")
    @classmethod
    def _no_needs_check(cls, value: str) -> str:
        if NEEDS_CHECK_PATTERN.search(value):
            raise ValueError("[확인필요]가 남은 문장")
        return value

    @field_validator("source_url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"출처 URL이 http(s) 형식이 아님: {value!r}")
        return value


class KnowledgeClaim(BaseModel):
    """로드가 끝난 claim. 인덱싱과 검증이 쓰는 형태다."""

    model_config = ConfigDict(frozen=True)

    claim_id: str  # `<ingredient_id>/<section>/<순번>`
    ingredient_id: str
    section: str
    claim: Claim


class KnowledgeDoc(BaseModel):
    model_config = ConfigDict(frozen=True)

    ingredient_id: str
    name_ko: str
    file: str
    claims: tuple[KnowledgeClaim, ...]

    def section_claims(self, section: str) -> list[KnowledgeClaim]:
        return [c for c in self.claims if c.section == section]

    def empty_sections(self) -> list[str]:
        present = {c.section for c in self.claims}
        return [s for s in KNOWLEDGE_SECTIONS if s not in present]


def check_knowledge_dir(
    directory: Path = KNOWLEDGE_DIR, *, known_ingredient_ids: Collection[str] | None = None
) -> tuple[list[KnowledgeDoc], list[Problem]]:
    """문서와 문제 목록을 함께 돌려준다. 보고용(lint)이 쓴다. 인덱싱에는 `load_knowledge`를 쓴다."""
    docs: list[KnowledgeDoc] = []
    problems: list[Problem] = []
    for path in sorted(directory.glob("*.yaml")):
        doc, found = _read_file(path, known_ingredient_ids)
        problems += found
        if doc is not None:
            docs.append(doc)
    seen = Counter(d.ingredient_id for d in docs)
    for ingredient_id, count in seen.items():
        if count > 1:
            files = ", ".join(d.file for d in docs if d.ingredient_id == ingredient_id)
            problems.append(Problem(file=files, where="", message=f"성분 id 중복: {ingredient_id}"))
    return docs, problems


def load_knowledge(
    directory: Path = KNOWLEDGE_DIR, *, known_ingredient_ids: Collection[str] | None = None
) -> list[KnowledgeDoc]:
    """지식 문서를 읽는다. 하나라도 규칙을 어기면 `KnowledgeError`로 전체를 거부한다."""
    docs, problems = check_knowledge_dir(directory, known_ingredient_ids=known_ingredient_ids)
    if problems:
        raise KnowledgeError(problems)
    return docs


def iter_claims(docs: Iterable[KnowledgeDoc]) -> Iterable[KnowledgeClaim]:
    for doc in docs:
        yield from doc.claims


def _read_file(
    path: Path, known_ids: Collection[str] | None
) -> tuple[KnowledgeDoc | None, list[Problem]]:
    name = path.name
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        return None, [Problem(file=name, where="", message=f"YAML을 읽지 못함: {error}")]
    if not isinstance(data, dict):
        return None, [Problem(file=name, where="", message="최상위가 매핑(키: 값)이 아님")]

    problems: list[Problem] = []
    for key in sorted(set(data) - {"ingredient_id", "name_ko", "sections"}):
        problems.append(Problem(file=name, where=str(key), message="알 수 없는 필드"))
    ingredient_id = str(data.get("ingredient_id") or "").strip()
    name_ko = str(data.get("name_ko") or "").strip()
    if not ingredient_id:
        problems.append(Problem(file=name, where="ingredient_id", message="값이 없음"))
    elif known_ids is not None and ingredient_id not in known_ids:
        problems.append(
            Problem(
                file=name, where="ingredient_id", message=f"성분 마스터에 없음: {ingredient_id}"
            )
        )
    if not name_ko:
        problems.append(Problem(file=name, where="name_ko", message="값이 없음"))

    claims, section_problems = _read_sections(name, ingredient_id, data.get("sections") or {})
    problems += section_problems
    if problems:
        return None, problems
    return KnowledgeDoc(
        ingredient_id=ingredient_id, name_ko=name_ko, file=name, claims=tuple(claims)
    ), []


def _read_sections(
    file: str, ingredient_id: str, sections: object
) -> tuple[list[KnowledgeClaim], list[Problem]]:
    if not isinstance(sections, dict):
        return [], [Problem(file=file, where="sections", message="매핑이 아님")]
    claims: list[KnowledgeClaim] = []
    problems: list[Problem] = []
    for section, items in sections.items():
        if section not in KNOWLEDGE_SECTIONS:
            problems.append(
                Problem(file=file, where=str(section), message=f"알 수 없는 섹션 이름: {section!r}")
            )
            continue
        if items is None:
            continue  # 비어 있는 섹션은 정상이다
        if not isinstance(items, list):
            problems.append(Problem(file=file, where=section, message="목록이 아님"))
            continue
        for number, item in enumerate(items):
            where = f"{section}[{number}]"
            try:
                claim = Claim.model_validate(item)
            except ValidationError as error:
                problems += [
                    Problem(file=file, where=_join(where, _field(e)), message=_message(e))
                    for e in error.errors()
                ]
                continue
            claims.append(
                KnowledgeClaim(
                    claim_id=f"{ingredient_id}/{section}/{number}",
                    ingredient_id=ingredient_id,
                    section=section,
                    claim=claim,
                )
            )
    return claims, problems


def _join(where: str, field: str) -> str:
    return f"{where}.{field}" if field else where


def _field(error: dict) -> str:  # type: ignore[type-arg]
    return ".".join(str(part) for part in error["loc"])


def _message(error: dict) -> str:  # type: ignore[type-arg]
    if error["type"] == "missing":
        return "필수 항목이 없음"
    return str(error["msg"]).removeprefix("Value error, ")


_RULE_LOCATOR = re.compile(r"\[rule:([^\]]+)\]")


def rule_ingredient_map(docs: Iterable[KnowledgeDoc]) -> dict[str, str]:
    """규칙 id → 그 규칙을 근거로 쓴 지식 문서의 성분 id. 근거 위치(`[rule:...]`)에서 읽는다."""
    mapping: dict[str, str] = {}
    for claim in iter_claims(docs):
        for rule_id in _RULE_LOCATOR.findall(claim.claim.evidence_locator):
            mapping.setdefault(rule_id, claim.ingredient_id)
    return mapping
