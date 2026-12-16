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


# --- D8: 가능성 근거를 확정처럼 쓰지 못하게 / D5: 사용한도를 허용처럼 쓰지 못하게 ----------------

POSSIBLE = EvidenceItem(
    id="R3",
    source_type="regulation",
    ingredient="하이드로젠퍼옥사이드",
    text="별표 2 항목 '과산화수소'에 해당한다(해당 가능성(확인 필요)). 비고: 기타 제품 사용금지.",
    source_ref="고시 별표 2 #3",
    confidence="possible",
)
CONFIRMED = EvidenceItem(
    id="R4",
    source_type="regulation",
    ingredient="페녹시에탄올",
    text="별표 2 항목 '페녹시에탄올'에 해당한다(확정). 사용한도: 1.0%.",
    source_ref="고시 별표 2 #1",
    confidence="confirmed",
)


def codes_with(claims: list[Claim], evidence: list[EvidenceItem]) -> list[tuple[str, int | None]]:
    return [(i.code, i.claim_index) for i in deterministic_checks(claims, evidence, EMPTY)]


def test_d8_possible_evidence_cited_without_a_hedge_is_blocked() -> None:
    """실제 출력 첫 검토: "하이드로젠퍼옥사이드는 기타 제품에는 사용할 수 없습니다. [R3]" (#1).

    근거는 가능성인데 문장이 확정처럼 읽혔고, LLM 검사(judge)는 이를 통과시켰다.
    """
    evidence = [POSSIBLE, CONFIRMED]
    bad = llm_claim("하이드로젠퍼옥사이드는 기타 제품에는 사용금지이다.", ["R3"])
    cited_late = llm_claim("페녹시에탄올의 사용한도는 1.0%이다.", ["R4", "R3"])  # R3를 곁들여 인용

    assert ("D8", 0) in codes_with([bad, llm_claim("x", ["R4"])], evidence)
    assert ("D8", 0) in codes_with([cited_late, llm_claim("y", ["R3"])], evidence)


def test_d8_passes_with_a_hedge_and_ignores_confirmed_or_fixed_claims() -> None:
    evidence = [POSSIBLE, CONFIRMED]
    hedged = llm_claim(
        "하이드로젠퍼옥사이드는 해당 가능성이 있어 확인이 필요하며 비고는 기타 제품 사용금지다.",
        ["R3"],
    )
    hedged_short = llm_claim("해당 여부는 확인이 필요하다. 비고: 기타 제품에는 사용금지.", ["R3"])
    confirmed = llm_claim("페녹시에탄올의 사용한도는 1.0%이다.", ["R4"])
    fixed = Claim(text=POSSIBLE.text, polarity="caution", source_ids=["R3"], origin="fixed")

    assert all(c != "D8" for c, _ in codes_with([hedged, hedged_short, confirmed], evidence))
    assert all(
        c != "D8" for c, _ in codes_with([fixed, confirmed], evidence)
    )  # 고정 문장은 대상 아님


def test_d5_blocks_a_limit_written_as_permission_but_allows_neutral_wording() -> None:
    """첫 검토: "산화염모제에는 2.0 %까지 사용할 수 있습니다" (#2). 한도는 허용이 아니다."""
    for phrase in [
        "산화염모제에는 2.0%까지 사용할 수 있습니다.",
        "페녹시에탄올은 1.0% 사용 가능하다.",
        "1.0%까지는 써도 된다.",
        "1.0% 이하는 허용된다.",
        "1.0%까지 사용해도 된다.",
    ]:
        assert ("D5", 0) in codes([llm_claim(phrase, ["R1", "K1"])]), phrase
    for phrase in [
        "페녹시에탄올의 사용한도는 1.0%로 정해져 있다.",
        "기타 제품에는 사용할 수 없습니다.",  # 금지 사실은 허용이 아니다
        "한도 준수 여부는 판단할 수 없다. 사용 가능성은 판단하지 않았다.",  # 1.0 외 숫자 없음
    ]:
        assert ("D5", 0) not in codes([llm_claim(phrase, ["R1", "K1"])]), phrase
