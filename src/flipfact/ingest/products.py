# ruff: noqa: E501  (한국어 설명 줄 길이)
"""제품 전성분 원문 수집·저장·로드.

- 웹 페이지에 **텍스트로 실려 있는** 전성분만 옮긴다. 이미지는 읽지 않고, 기억이나 추측으로 채우지 않는다.
- 원문은 수정하지 않는다. 줄바꿈만 `\\r\\n` → `\\n`으로 통일하고(커밋 시 줄바꿈 통일 규칙),
  통일한 텍스트의 sha256을 헤더에 남겨 이후 변경을 감지한다.
"""

import hashlib
import html
import json
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict

HEADER_PREFIX = "### "
FIELD_SEPARATOR = " | "
INNISFREE_LABEL = "화장품법에 따라 기재 표시하여야하는 모든 성분"
_JSON_STRING = r'"((?:[^"\\]|\\.)*)"'
_INNISFREE_PATTERN = re.compile(
    r'"' + re.escape(INNISFREE_LABEL) + r'\s*",' + _JSON_STRING,
)
_INNISFREE_TITLE_PATTERN = re.compile(r"<title>(.*?)</title>", re.DOTALL)
_CAFE24_PATTERN = re.compile(r"<h2>\s*전성분\s*</h2>.*?<li>(.*?)</li>", re.DOTALL)
_EDITOR_BOX_PATTERN = re.compile(
    r"<p>\s*전성분\s*</p>.*?<div class=\"editor-box\">(.*?)</div>", re.DOTALL
)
_BR_PATTERN = re.compile(r"<br\s*/?>", re.IGNORECASE)
_OG_TITLE_PATTERN = re.compile(r'<meta property="og:title" content="([^"]*)"')
_OBF_TEXT_PATTERN = re.compile(
    r'id="panel_ingredients_content".*?<div class="panel_text">\s*(.*?)\s*</div>',
    re.DOTALL,
)
_OBF_CATEGORY_PATTERN = re.compile(r'id="field_categories_value">(.*?)</span>', re.DOTALL)
_OBF_TITLE_PATTERN = re.compile(r'<meta property="og:title" content="([^"]*)"')
_TAG_PATTERN = re.compile(r"<[^>]+>")
_COMMENT_PATTERN = re.compile(r"<!--.*?-->", re.DOTALL)
_LANGUAGE_LABEL_PATTERN = re.compile(r"<strong>.*?</strong>", re.DOTALL)


class ProductRecord(BaseModel):
    """수집한 제품 하나. `raw_text`는 원문 그대로(줄바꿈 통일만)."""

    model_config = ConfigDict(frozen=True)

    product_id: str
    category: str
    source_url: str
    accessed: str
    language: str
    name: str
    raw_text: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw_text.encode("utf-8")).hexdigest()


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_innisfree_page(page: str) -> tuple[str, str] | None:
    """(제품명, 전성분 원문). 전성분 텍스트가 페이지에 없으면 None."""
    match = _INNISFREE_PATTERN.search(page)
    if match is None:
        return None
    text = normalize_newlines(json.loads(f'"{match.group(1)}"'))
    if not text.strip():
        return None
    title_match = _INNISFREE_TITLE_PATTERN.search(page)
    title = html.unescape(title_match.group(1)).split(" | ")[0].strip() if title_match else ""
    return title, text


def parse_cafe24_page(page: str) -> tuple[str, str] | None:
    """(제품명, 전성분 원문). `<h2>전성분</h2>` 아래 목록에 텍스트로 실린 페이지(아모레퍼시픽 계열 공식몰).

    염모제는 `제1제 ... | 제2제 ...`처럼 한 칸에 여러 제(劑)가 들어 있고, 그대로 둔다.
    """
    match = _CAFE24_PATTERN.search(page) or _EDITOR_BOX_PATTERN.search(page)
    if match is None:
        return None
    body = _TAG_PATTERN.sub("", _BR_PATTERN.sub("\n", match.group(1)))
    text = normalize_newlines(html.unescape(body)).strip()
    if not text:
        return None
    title_match = _OG_TITLE_PATTERN.search(page)
    title = html.unescape(title_match.group(1)).split(" | ")[0].strip() if title_match else ""
    return title, text


_AROMATICA_PATTERN = re.compile(r"<li><span>전성분</span><span>(.*?)</span></li>", re.DOTALL)


def parse_aromatica_page(page: str) -> tuple[str, str] | None:
    """(제품명, 전성분 원문). 아로마티카 공식몰: 제품 정보 목록의 `<li><span>전성분</span><span>…`.

    상단 탭에도 성분이 있지만 `<span>`마다 하나씩이고 구분자가 없어서(붙여 읽으면 이름이 합쳐진다),
    쉼표로 구분된 텍스트가 실린 이 목록을 쓴다.
    """
    match = _AROMATICA_PATTERN.search(page)
    if match is None:
        return None
    text = normalize_newlines(html.unescape(_TAG_PATTERN.sub("", match.group(1)))).strip()
    if not text:
        return None
    title_match = _INNISFREE_TITLE_PATTERN.search(page)  # <title>제품명 | 아로마티카</title>
    title = html.unescape(title_match.group(1)).split(" | ")[0].strip() if title_match else ""
    return title, text


def parse_obf_page(page: str) -> tuple[str, str, str] | None:
    """(제품명, 사이트 카테고리, 전성분 원문). 전성분 텍스트가 없으면 None."""
    match = _OBF_TEXT_PATTERN.search(page)
    if match is None:
        return None
    # 페이지가 덧붙인 주석·언어 표지(<strong>French: </strong>)는 성분 원문이 아니라 마크업이다.
    markup_free = _TAG_PATTERN.sub(
        "", _LANGUAGE_LABEL_PATTERN.sub("", _COMMENT_PATTERN.sub("", match.group(1)))
    )
    text = normalize_newlines(html.unescape(markup_free)).strip()
    if not text:
        return None
    title_match = _OBF_TITLE_PATTERN.search(page)
    name = html.unescape(title_match.group(1)) if title_match else ""
    category_match = _OBF_CATEGORY_PATTERN.search(page)
    category = ""
    if category_match:
        category = html.unescape(_TAG_PATTERN.sub("", category_match.group(1))).strip()
    return name, category, text


def format_record(record: ProductRecord) -> str:
    fields = [
        f"{HEADER_PREFIX}{record.product_id}",
        record.category,
        f"출처: {record.source_url}",
        f"접근일: {record.accessed}",
        f"언어: {record.language}",
        f"제품명: {record.name}",
        f"sha256: {record.sha256}",
    ]
    for field in fields:
        if FIELD_SEPARATOR in field:
            raise ValueError(f"헤더 필드에 구분자가 들어 있다: {field!r}")
    return FIELD_SEPARATOR.join(fields) + "\n" + record.raw_text + "\n"


def write_records(path: Path, records: list[ProductRecord], preface: str) -> None:
    body = "\n".join(format_record(r) for r in records)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(preface.rstrip("\n") + "\n\n" + body, encoding="utf-8", newline="\n")


def load_records(path: Path) -> list[ProductRecord]:
    """파일을 읽어 레코드로 되돌린다. 해시가 맞지 않거나 헤더가 깨지면 에러로 거부한다."""
    lines = path.read_text(encoding="utf-8").split("\n")
    records: list[ProductRecord] = []
    index = 0
    while index < len(lines):
        if not lines[index].startswith(HEADER_PREFIX):
            index += 1
            continue
        header = lines[index][len(HEADER_PREFIX) :].split(FIELD_SEPARATOR)
        if len(header) != 7:
            raise ValueError(f"헤더 필드 수가 7이 아니다: {lines[index]!r}")
        index += 1
        body: list[str] = []
        while index < len(lines) and not lines[index].startswith(HEADER_PREFIX):
            body.append(lines[index])
            index += 1
        text = "\n".join(body).strip("\n")
        record = ProductRecord(
            product_id=header[0],
            category=header[1],
            source_url=_strip_label(header[2], "출처: "),
            accessed=_strip_label(header[3], "접근일: "),
            language=_strip_label(header[4], "언어: "),
            name=_strip_label(header[5], "제품명: "),
            raw_text=text,
        )
        if record.sha256 != _strip_label(header[6], "sha256: "):
            raise ValueError(f"원문 해시가 헤더와 다르다: {record.product_id}")
        records.append(record)
    ids = [r.product_id for r in records]
    if len(ids) != len(set(ids)):
        raise ValueError("product_id가 중복되었다")
    return records


def _strip_label(field: str, label: str) -> str:
    if not field.startswith(label):
        raise ValueError(f"필드 이름이 {label!r}이 아니다: {field!r}")
    return field[len(label) :]


MANIFEST_FIELDS = [
    "product_id",
    "language",
    "category",
    "name",
    "source_url",
    "accessed",
    "sha256",
]


def write_manifest(path: Path, records: list[ProductRecord]) -> None:
    """원문 없이 출처와 해시만 남기는 목록. 원문을 저장소에 두지 않는 제품의 재현 근거다."""
    import csv

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS, lineterminator="\n")
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    "product_id": record.product_id,
                    "language": record.language,
                    "category": record.category,
                    "name": record.name,
                    "source_url": record.source_url,
                    "accessed": record.accessed,
                    "sha256": record.sha256,
                }
            )


def verify_against_manifest(records: list[ProductRecord], manifest: Path) -> list[str]:
    """로컬 원문이 매니페스트의 해시와 다른 product_id 목록. 원문이 없는 항목은 `missing:`으로 표시."""
    import csv

    with manifest.open(encoding="utf-8", newline="") as f:
        expected = {row["product_id"]: row["sha256"] for row in csv.DictReader(f)}
    actual = {r.product_id: r.sha256 for r in records}
    problems = [f"missing:{pid}" for pid in expected if pid not in actual]
    problems += [pid for pid, sha in actual.items() if pid in expected and expected[pid] != sha]
    problems += [f"unknown:{pid}" for pid in actual if pid not in expected]
    return problems


def load_available_records(directory: Path) -> list[ProductRecord]:
    """디렉터리에 있는 전성분 파일을 모두 읽는다. 저장소에 없는 로컬 전용 파일은 없을 수 있다."""
    records: list[ProductRecord] = []
    for name in ("ingredients_raw.txt", "ingredients_en_obf.txt"):
        path = directory / name
        if path.exists():
            records.extend(load_records(path))
    return records
