# ruff: noqa: E501  (한국어 설명 줄 길이)
"""제품 전성분 텍스트 수집. 사용법:
  uv run python scripts/collect_products.py crawl-innisfree   # 사이트맵의 제품 페이지에서 후보를 모은다 (data/processed)
  uv run python scripts/collect_products.py crawl-cafe24 미쟝센 https://miseenscene.com/sitemap.xml   # 같은 틀의 공식몰
  uv run python scripts/collect_products.py crawl-obf         # Open Beauty Facts(ODbL)에서 영문 후보를 모은다
  uv run python scripts/collect_products.py build             # 후보에서 규칙대로 골라 ingredients_raw.txt를 쓴다
robots.txt가 막는 URL은 받지 않는다. 텍스트 전성분이 없는 페이지는 건너뛰고 건수를 보고한다.
"""

import json
import re
import sys
from datetime import date
from pathlib import Path

from flipfact.clients.web_pages import RobotsDisallowedError, WebPageClient
from flipfact.config import PRODUCTS_RAW_DIR
from flipfact.ingest.products import (
    ProductRecord,
    load_available_records,
    parse_aromatica_page,
    parse_cafe24_page,
    parse_innisfree_page,
    parse_obf_page,
    verify_against_manifest,
    write_manifest,
    write_records,
)
from flipfact.normalize.parser import parse_ingredients

SITEMAP = "https://www.innisfree.com/sitemap/product-sitemap.xml"
CANDIDATES = Path("data/processed/products_candidates_ko.json")
CANDIDATES_EN = Path("data/processed/products_candidates_en.json")
OBF_BASE = "https://world.openbeautyfacts.org"
# 영문 10개를 카테고리별로 고르게 모은다. (카테고리, 개수)
OBF_CATEGORIES: list[tuple[str, int]] = [
    ("shampoos", 2),
    ("face-creams", 2),
    ("sunscreens", 2),
    ("deodorants", 1),
    ("shower-gels", 1),
    ("lipsticks", 1),
    ("hand-creams", 1),
]
OBF_MAX_PAGES_PER_CATEGORY = 25
OUTPUT = PRODUCTS_RAW_DIR / "ingredients_raw.txt"  # 브랜드 원문: 로컬 전용(gitignore)
OUTPUT_EN = PRODUCTS_RAW_DIR / "ingredients_en_obf.txt"  # Open Beauty Facts: ODbL, 커밋
MANIFEST = Path("data/manifests/products_manifest.csv")

# (카테고리, 이름 키워드 정규식, 목표 개수). 위에서부터 처음 맞는 카테고리 하나만 배정한다.
CATEGORY_RULES: list[tuple[str, str, int]] = [
    ("염색약", r"염색|컬러크림|헤어\s*컬러", 1),
    ("샴푸", r"샴푸", 2),
    ("바디워시", r"바디\s*워시|샤워", 2),
    (
        "립 제품",
        r"립밤|립스틱|립\s*(?:글로스|오일|마스크|트리트먼트|슬리핑)|틴트|(?<![가-힣])립",
        2,
    ),
    ("선크림", r"선크림|선스크린|선스틱|선세럼|자외선|UV|선\s*에센스|선\s*젤", 3),
    ("클렌저", r"클렌징|클렌저|폼|세안|워시", 3),
    ("스킨/토너", r"스킨|토너|토닉", 3),
    ("크림", r"크림", 3),
    ("세럼/에센스", r"세럼|에센스|앰플", 3),
]
PREFACE = """\
# 제품 전성분 원문 (Phase 02 평가셋의 재료)
# - 웹 페이지에 텍스트로 실린 전성분만 옮겼다. 이미지는 읽지 않았고, 기억·추측으로 채운 항목은 없다.
# - 원문은 수정하지 않았다. 줄바꿈만 CRLF -> LF로 통일했고, 통일한 텍스트의 sha256을 헤더에 남겼다.
# - 영문(en-*)은 Open Beauty Facts(ODbL)의 사용자 입력 텍스트라 오탈자·OCR 흔적이 있을 수 있고, 그것도 그대로 둔다.
# - 카테고리는 제품명 키워드로 추정한 값이다 (사이트의 공식 분류가 아니다).
# - 형식: ### id | 카테고리 | 출처 | 접근일 | 언어 | 제품명 | sha256  다음 줄부터 다음 ###까지가 원문.
"""


PREFACE_EN = """\
# Open Beauty Facts 영문 전성분 7개 (Phase 02 평가셋)
# 출처: Open Beauty Facts (https://world.openbeautyfacts.org), 제품별 URL은 각 헤더에 있다.
# Contains information from Open Beauty Facts, which is made available under the
# Open Database License (ODbL 1.0, https://opendatacommons.org/licenses/odbl/1-0/).
# 개별 내용은 Database Contents License(DbCL 1.0)를 따른다. 이 파일은 같은 ODbL 조건으로 공유한다.
# 원문은 수정하지 않았다(오탈자 포함). 페이지 주석·언어 표지(<strong>French:</strong>)만 뺐다.
# 형식: ### id | 카테고리 | 출처 | 접근일 | 언어 | 제품명 | sha256  다음 줄부터 다음 ###까지가 원문.
"""


def verify() -> None:
    problems = verify_against_manifest(load_available_records(PRODUCTS_RAW_DIR), MANIFEST)
    print("모두 일치" if not problems else f"불일치/누락 {len(problems)}개: {problems}")


def crawl_innisfree() -> None:
    client = WebPageClient()
    sitemap = client.get_text(SITEMAP)
    urls = re.findall(r"<loc>([^<]+)</loc>", sitemap)
    found: list[dict[str, str]] = []
    skipped = {"no_text": 0, "robots": 0, "error": 0}
    for url in urls:
        try:
            parsed = parse_innisfree_page(client.get_text(url))
        except RobotsDisallowedError:
            skipped["robots"] += 1
            continue
        except Exception:  # 개별 페이지 오류가 전체 수집을 멈추지 않게 한다 (건수는 보고)
            skipped["error"] += 1
            continue
        if parsed is None:
            skipped["no_text"] += 1
            continue
        found.append({"url": url, "name": parsed[0], "text": parsed[1]})
    CANDIDATES.parent.mkdir(parents=True, exist_ok=True)
    CANDIDATES.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"사이트맵 {len(urls)}개 중 전성분 텍스트 {len(found)}개, 건너뜀 {skipped}")


def looks_english(text: str) -> bool:
    """영문 INCI로 보이는가: ASCII 위주이고 water/aqua가 들어 있다."""
    ascii_ratio = sum(ch.isascii() for ch in text) / len(text)
    lowered = text.lower()
    return ascii_ratio > 0.99 and ("water" in lowered or "aqua" in lowered)


NEW_BRAND_RULES: list[tuple[str, str]] = [
    ("염색약", r"헬로\s*버블|헬로\s*크림|헬로\s*쿠션|염색|컬러\s*크림|컬링"),
    ("샴푸", r"샴푸"),
    ("바디워시", r"바디\s*워시|샤워"),
    ("립 제품", r"립밤|립스틱|립\s*(?:글로스|오일|마스크|트리트먼트|슬리핑)|틴트|(?<![가-힣])립"),
    ("선크림", r"선크림|선스틱|선\s*세럼|자외선|UV|선\s*에센스|선\s*젤|선\s*쿠션"),
    ("클렌저", r"클렌징|클렌저|폼|세안|워시"),
    ("스킨/토너", r"스킨|토너|토닉"),
    ("로션", r"로션"),
    ("크림", r"크림"),
    ("세럼/에센스", r"세럼|에센스|앰플"),
    ("헤어케어", r"트리트먼트|헤어|린스|컨디셔너|팩"),
]
NEW_BRANDS = ["미쟝센", "마몽드", "아로마티카"]
PARSERS = {"아로마티카": parse_aromatica_page}
PER_BRAND_PER_CATEGORY = 2
PER_BRAND_MAX = 8


def crawl_cafe24(brand: str, sitemap_url: str) -> None:
    client = WebPageClient()
    urls = [
        u
        for u in re.findall(r"<loc>([^<]+)</loc>", client.get_text(sitemap_url))
        if re.search(r"/product/[^/]+/\d+/$", u)
    ]
    found: list[dict[str, str]] = []
    skipped = {"no_text": 0, "robots": 0, "error": 0}
    for url in urls:
        try:
            parsed = PARSERS.get(brand, parse_cafe24_page)(client.get_text(url))
        except RobotsDisallowedError:
            skipped["robots"] += 1
            continue
        except Exception:
            skipped["error"] += 1
            continue
        if parsed is None:
            skipped["no_text"] += 1
            continue
        found.append({"url": url, "name": parsed[0], "text": parsed[1]})
    path = Path(f"data/processed/products_candidates_{brand}.json")
    path.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{brand}: 제품 페이지 {len(urls)}개 중 전성분 텍스트 {len(found)}개, 건너뜀 {skipped}")


def crawl_obf() -> None:
    client = WebPageClient()
    found: list[dict[str, str]] = []
    for category, wanted in OBF_CATEGORIES:
        listing = client.get_text(f"{OBF_BASE}/category/{category}")
        paths = list(dict.fromkeys(re.findall(r"/product/[0-9]+(?:/[^\"'\\\s<>]*)?", listing)))
        got = 0
        for path in paths[:OBF_MAX_PAGES_PER_CATEGORY]:
            if got >= wanted:
                break
            url = OBF_BASE + path
            parsed = parse_obf_page(client.get_text(url))
            if parsed is None or not looks_english(parsed[2]):
                continue
            found.append(
                {
                    "url": url,
                    "name": parsed[0],
                    "site_category": parsed[1],
                    "query_category": category,
                    "text": parsed[2],
                }
            )
            got += 1
        print(f"{category}: {got}/{wanted}")
    CANDIDATES_EN.parent.mkdir(parents=True, exist_ok=True)
    CANDIDATES_EN.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"영문 후보 {len(found)}개")


def categorize(name: str) -> str | None:
    for category, pattern, _ in CATEGORY_RULES:
        if re.search(pattern, name):
            return category
    return None


REVIEW_OUTPUT = Path("data/manual/product_review.csv")
MIN_TOKENS = 5
SET_PATTERN = r"세트|듀오|키트"
MAX_BRAND_SHARE = 0.5
EN_NOTES = {
    "en-001": "제품명은 프랑스어, 성분은 영문 INCI 표기(Aqua, Parfum 등)임을 확인함",
    "en-005": "제품명은 프랑스어, 성분은 INCI 표기이고 소문자 나열. `alcohol denat.`처럼 마침표가 붙은 INCI가 있음",
    "en-006": "제품명은 프랑스어, 성분은 INCI 표기이나 끝에 프랑스어 각주(`*Ingrédient issu de l'Agriculture Biologique.`)가 붙어 있음",
    "en-007": "제품명은 독일어, 성분은 INCI 표기이나 끝에 제품 코드(`[PR-0003707]`)가 붙어 있음",
}


def write_review(records: list[ProductRecord]) -> None:
    """평가셋에 쓸지 말지(포함/제외)와 이유를 기록한다. 원문 파일에서는 지우지 않는다."""
    import csv

    brand_of = {r.product_id: r.category.rsplit(", ", 1)[-1].rstrip(")") for r in records}
    rows: list[dict[str, str]] = []
    excluded: set[str] = set()
    for record in records:
        if record.language != "ko":
            continue
        count = len(parse_ingredients(record.raw_text))
        if count < MIN_TOKENS:
            reason = f"성분이 {count}개뿐이라 화장품 전성분표가 아니다 ({record.name})"
        elif re.search(SET_PATTERN, record.name):
            reason = f"여러 제품의 성분이 한 칸에 섞인 세트 제품이다 ({record.name})"
        else:
            continue
        excluded.add(record.product_id)
        rows.append({"product_id": record.product_id, "status": "exclude", "reason": reason})
    kept = [r for r in records if r.language == "ko" and r.product_id not in excluded]
    others = sum(brand_of[r.product_id] != "이니스프리" for r in kept)
    innisfree = [r for r in kept if brand_of[r.product_id] == "이니스프리"]
    cap = int(MAX_BRAND_SHARE * (others + len(innisfree)))  # 한 브랜드 상한
    cap = min(cap, others) if others else len(innisfree)
    for record in innisfree[cap:]:
        rows.append(
            {
                "product_id": record.product_id,
                "status": "exclude",
                "reason": f"한 브랜드가 한국어 제품의 50%를 넘지 않게 하는 상한({cap}개) 초과. 뒤쪽 제품부터 제외",
            }
        )
    for record in records:
        if record.product_id in EN_NOTES:
            rows.append(
                {
                    "product_id": record.product_id,
                    "status": "include",
                    "reason": EN_NOTES[record.product_id],
                }
            )
    REVIEW_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with REVIEW_OUTPUT.open("w", encoding="utf-8", newline="\n") as f:
        writer = csv.DictWriter(
            f, fieldnames=["product_id", "status", "reason"], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)


def build() -> None:
    candidates = json.loads(CANDIDATES.read_text(encoding="utf-8"))
    quota = {category: limit for category, _, limit in CATEGORY_RULES}
    taken: dict[str, int] = {}
    seen_text: set[str] = set()
    records: list[ProductRecord] = []
    for item in candidates:
        category = categorize(item["name"])
        if category is None or taken.get(category, 0) >= quota[category]:
            continue
        if item["text"] in seen_text:  # 용량만 다른 같은 제품은 한 번만
            continue
        seen_text.add(item["text"])
        taken[category] = taken.get(category, 0) + 1
        records.append(
            ProductRecord(
                product_id=f"ko-{len(records) + 1:03d}",
                category=f"{category}(이름 기반 추정, 이니스프리)",
                source_url=item["url"],
                accessed=date.today().isoformat(),
                language="ko",
                name=item["name"],
                raw_text=item["text"],
            )
        )
    for brand in NEW_BRANDS:
        path = Path(f"data/processed/products_candidates_{brand}.json")
        if not path.exists():
            continue
        per_category: dict[str, int] = {}
        brand_count = 0
        for item in json.loads(path.read_text(encoding="utf-8")):
            category = next(
                (c for c, pattern in NEW_BRAND_RULES if re.search(pattern, item["name"])), "기타"
            )
            if per_category.get(category, 0) >= PER_BRAND_PER_CATEGORY:
                continue
            if brand_count >= PER_BRAND_MAX or item["text"] in seen_text:
                continue
            if len(parse_ingredients(item["text"])) < MIN_TOKENS:
                continue  # 성분표가 아닌 값(예: 아이오페 페이지의 '상세정보')은 수집 실패로 본다
            seen_text.add(item["text"])
            per_category[category] = per_category.get(category, 0) + 1
            brand_count += 1
            records.append(
                ProductRecord(
                    product_id=f"ko-{len(records) + 1:03d}",
                    category=f"{category}(이름 기반 추정, {brand})",
                    source_url=item["url"],
                    accessed=date.today().isoformat(),
                    language="ko",
                    name=item["name"],
                    raw_text=item["text"],
                )
            )
    if CANDIDATES_EN.exists():
        for item in json.loads(CANDIDATES_EN.read_text(encoding="utf-8")):
            records.append(
                ProductRecord(
                    product_id=f"en-{sum(r.language == 'en' for r in records) + 1:03d}",
                    category=f"{item['query_category']}(사이트 카테고리: {item['site_category']})",
                    source_url=item["url"],
                    accessed=date.today().isoformat(),
                    language="en",
                    name=item["name"],
                    raw_text=item["text"],
                )
            )
    write_records(OUTPUT, [r for r in records if r.language == "ko"], PREFACE)
    write_records(OUTPUT_EN, [r for r in records if r.language == "en"], PREFACE_EN)
    write_manifest(MANIFEST, records)
    write_review(records)
    print(f"{len(records)}개 기록: {taken}")


if __name__ == "__main__":
    command, *rest = sys.argv[1:]
    {
        "crawl-innisfree": crawl_innisfree,
        "crawl-cafe24": crawl_cafe24,
        "crawl-obf": crawl_obf,
        "build": build,
        "verify": verify,
    }[command](*rest)
