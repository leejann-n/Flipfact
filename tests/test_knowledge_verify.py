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


def test_template_extraction_roundtrips_every_template() -> None:
    from flipfact.rag.templates import BY_ID, extract, render

    samples = {
        "definition": {"name_ko": "가", "origin_definition": "나"},
        "annex1_listed": {"law_name": "법", "rule_name": "이름"},
        "annex1_condition": {"rule_name": "이름", "condition_text": "a / b"},
        "annex2_limit": {"law_name": "법", "rule_name": "이름", "limit_raw": "1%"},
        "annex2_listed": {"law_name": "법", "rule_name": "이름"},
        "annex2_note": {"rule_name": "이름", "note_raw": "단서"},
        "annex2_footnote": {"rule_name": "이름", "footnote_text": "각주"},
    }
    assert set(samples) == set(BY_ID)  # 틀이 늘면 이 시험도 늘려야 한다
    for template_id, values in samples.items():
        found = extract(render(template_id, **values))
        assert found is not None and found[0].id == template_id and found[1] == values


def make_doc(text: str, locator: str, section: str = "regulation") -> KnowledgeDoc:
    claim = Claim(
        text=text,
        source_url="https://example.go.kr",
        source_title="t",
        accessed=DAY,
        evidence_locator=locator,
    )
    item = KnowledgeClaim(
        claim_id="i/regulation/0", ingredient_id="i", section=section, claim=claim
    )
    return KnowledgeDoc(ingredient_id="i", name_ko="페녹시에탄올", file="i.yaml", claims=(item,))


def values_problems(doc: KnowledgeDoc):  # type: ignore[no-untyped-def]
    from flipfact.rag.verify import verify_template_values

    problems, _ = verify_template_values([doc], {RULE.id: RULE}, {}, {"i": "페녹시에탄올"})
    return problems


LOCATOR = "고시 [rule:a2-보존제-0050]"
GOOD_TEXT = (
    "「화장품 안전기준 등에 관한 규정」 별표 2(사용상의 제한이 필요한 원료) "
    "'페녹시에탄올' 항목은 사용한도를 '1.0%'로 정한다."
)


def test_template_values_match_source_exactly() -> None:
    assert values_problems(make_doc(GOOD_TEXT, LOCATOR)) == []


def test_any_changed_slot_value_is_a_mismatch() -> None:
    for bad in (
        GOOD_TEXT.replace("1.0%", "1%"),
        GOOD_TEXT.replace("페녹시에탄올", "페녹시에탄올 "),
        GOOD_TEXT.replace("화장품 안전기준 등에 관한 규정", "화장품법"),
    ):
        assert any("원본 필드와 다름" in str(p) for p in values_problems(make_doc(bad, LOCATOR)))


def test_text_outside_any_template_is_rejected() -> None:
    problems = values_problems(make_doc("페녹시에탄올은 안전하다.", LOCATOR))

    assert "어느 틀과도 안 맞음" in str(problems[0])
