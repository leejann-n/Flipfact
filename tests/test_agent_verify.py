"""verify의 결정적 검사 D1~D7과 가드레일 키워드. LLM을 쓰지 않는다."""

from flipfact.agent.guardrails import check_medical, medical_notice
from flipfact.agent.models import Claim, EvidenceItem
from flipfact.agent.verify import deterministic_checks
from flipfact.analyze import Analysis
from flipfact.regulation.models import CheckReport

EVIDENCE = [
    EvidenceItem(
        id="R1",
        source_type="regulation",
        ingredient="페녹시에탄올",
        text="페녹시에탄올은 별표 2 제한 항목이다. 사용한도: 1.0%.",
        source_ref="고시 별표 2 #1",
    ),
    EvidenceItem(
        id="K1",
        source_type="knowledge",
        ingredient="페녹시에탄올",
        text="페녹시에탄올의 사용한도는 1.0%이다.",
        source_ref="chunk-1",
    ),
]
EMPTY = Analysis(tokens=[], report=CheckReport(tokens=[]))


def codes(claims: list[Claim]) -> list[tuple[str, int | None]]:
    return [(i.code, i.claim_index) for i in deterministic_checks(claims, EVIDENCE, EMPTY)]


def llm_claim(text: str, ids: list[str]) -> Claim:
    return Claim(text=text, polarity="caution", source_ids=ids)


def test_clean_claims_have_no_issue() -> None:
    assert codes([llm_claim("페녹시에탄올의 사용한도는 1.0%이다.", ["R1", "K1"])]) == []


def test_d1_claim_without_source_id() -> None:
    assert ("D1", 0) in codes([llm_claim("페녹시에탄올은 제한 항목이다.", [])])


def test_d2_unknown_source_id() -> None:
    assert ("D2", 0) in codes([llm_claim("페녹시에탄올은 제한 항목이다.", ["R1", "R7"])])


def test_d3_regulation_evidence_never_cited() -> None:
    assert ("D3", None) in codes([llm_claim("사용한도는 1.0%이다.", ["K1"])])


def test_d5_safety_assertions_are_blocked_for_llm_claims_only() -> None:
    for phrase in [
        "이 성분은 안전합니다.",
        "금지 성분이 없습니다.",
        "문제없다.",
        "걱정할 필요 없다.",
    ]:
        assert ("D5", 0) in codes([llm_claim(phrase, ["R1", "K1"])]), phrase
    fixed = Claim(text="안전합니다 1.0%", polarity="info", source_ids=["R1"], origin="fixed")
    assert [c for c in codes([fixed]) if c[0] == "D5"] == []


def test_d6_number_not_in_cited_evidence() -> None:
    assert ("D6", 0) in codes([llm_claim("사용한도는 5%이다.", ["R1", "K1"])])
    assert ("D6", 0) in codes([llm_claim("제한 성분이 3개 있다.", ["R1", "K1"])])


def test_d7_medical_wording() -> None:
    assert ("D7", 0) in codes([llm_claim("아토피 치료에 도움이 된다. 1.0%", ["R1", "K1"])])


def test_guard_topics_and_matched_keywords() -> None:
    result = check_medical("아토피가 있는데 스테로이드 연고 쓰는 중이고 임신 계획도 있어요")

    assert result.medical
    assert result.topics == ["질환", "임신·수유", "약물"]
    assert {"아토피", "스테로이드", "연고", "임신"} <= set(result.matched)
    assert medical_notice(result) and "의사·약사" in medical_notice(result)  # type: ignore[operator]


def test_guard_does_not_fire_on_ordinary_questions() -> None:
    for q in [None, "", "약산성 클렌저인가요?", "향이 강한 성분이 있나요?", "지성 피부에 맞아요?"]:
        assert not check_medical(q).medical, q
