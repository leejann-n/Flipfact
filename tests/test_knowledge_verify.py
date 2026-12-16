"""지식 claim 출처 대조(K4) 테스트."""

from datetime import date

from flipfact.rag.draft import draft_document
from flipfact.rag.knowledge import Claim, KnowledgeClaim, KnowledgeDoc
from flipfact.rag.verify import verify_claim, verify_docs
from flipfact.regulation.index import RuleRecord

RULE = RuleRecord(
    id="a2-보존제-0050",
    source_id="s",
    law_name="화장품 안전기준 등에 관한 규정",
    notice_no="식품의약품안전처고시 제2026-19호",
    effective_date="2026-03-18",
    annex=2,
    category="보존제",
    seq=50,
    name="페녹시에탄올",
    limit_raw="1.0%",
    note_raw="기타 제품에는 사용금지",
)
DEFINITION = "이 원료는 가지 Solanum melongena의 열매에서 추출한 것이다."
DAY = date(2026, 12, 15)


def item(text: str, locator: str) -> KnowledgeClaim:
    claim = Claim(
        text=text,
        source_url="https://example.go.kr",
        source_title="고시",
        accessed=DAY,
        evidence_locator=locator,
    )
    return KnowledgeClaim(
        claim_id="i/regulation/0", ingredient_id="i", section="regulation", claim=claim
    )


def check(text: str, locator: str = "고시 별표 2 보존제 #50 [rule:a2-보존제-0050]"):  # type: ignore[no-untyped-def]
    return verify_claim(item(text, locator), "페녹시에탄올", {RULE.id: RULE}, {})


def test_drafted_documents_pass_their_own_verification() -> None:
    doc = draft_document("i", "가지열매추출물", DEFINITION, [RULE], DAY, DAY)
    claims = [
        KnowledgeClaim(
            claim_id=f"i/{section}/{n}", ingredient_id="i", section=section, claim=Claim(**c)
        )
        for section, cs in doc["sections"].items()
        for n, c in enumerate(cs or [])
    ]
    knowledge = KnowledgeDoc(
        ingredient_id="i", name_ko="가지열매추출물", file="i.yaml", claims=tuple(claims)
    )

    assert verify_docs([knowledge], {RULE.id: RULE}, {"i": DEFINITION}) == []
    assert len(claims) == 3  # 정의 + 사용한도 + 단서


def test_correct_claim_passes() -> None:
    assert check("별표 2 '페녹시에탄올' 항목은 사용한도를 '1.0%'로 정한다.") == []


def test_changed_number_is_caught() -> None:
    problems = check("별표 2 '페녹시에탄올' 항목은 사용한도를 '1.5%'로 정한다.")

    messages = " ".join(str(p) for p in problems)
    assert "인용이 출처에 없음: 1.5%" in messages
    assert "숫자가 출처에 없음: 1.5" in messages


def test_number_outside_quotes_is_caught() -> None:
    problems = check("페녹시에탄올은 3% 넘게 쓰면 안 된다.")

    assert any("숫자가 출처에 없음: 3" in str(p) for p in problems)


def test_missing_tag_or_record_is_reported() -> None:
    assert "출처 표시가 없음" in str(check("문장", "별표 2")[0])
    assert "출처 레코드를 찾지 못함" in str(check("문장", "[rule:없는-id]")[0])
