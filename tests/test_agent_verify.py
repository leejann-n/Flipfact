"""verify의 결정적 검사 D1~D10과 가드레일 키워드. LLM을 쓰지 않는다."""
# ruff: noqa: E501  (한국어 설명 줄 길이)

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


# --- D9: 문장 안의 언어 혼입 -----------------------------------------------------------------

SAPROL = EvidenceItem(
    id="R5",
    source_type="regulation",
    ingredient="사프롤",
    text="성분표의 '사프롤'는 별표 1의 금지 항목 '사프롤(천연에센스에 자연적으로 함유되어 그 양이 최종제품에서 "
    "100ppm을 넘지 않는 경우는 제외)'에 해당한다(확정. 연결 방식: 성분표의 이름이 별표 항목 이름과 일치).",
    source_ref="고시 별표 1 #437",
    confidence="conditional",
)


def d9_codes(text: str, evidence: list[EvidenceItem] | None = None) -> list[str]:
    claim = llm_claim(text, ["R5"])
    return [
        i.code for i in deterministic_checks([claim], evidence or [SAPROL], EMPTY) if i.code == "D9"
    ]


def test_d9_blocks_the_japanese_mixed_sentence_from_the_real_run() -> None:
    """실제 재실행 출력(예시 3, 사프롤)에 일본어와 한자가 섞인 문장이 judge를 통과했다."""
    real = (
        "성분표의 사프롤은 별표 1 금지 항목 '사프롤(천연에센스에 자연적으로 함유되어 그 양이 최종제품에서 "
        "100ppm을 넘지 않는 경우는 제외)'에 해당します。성分 이름이 항목 이름과 일치하기 때문입니다."
    )

    assert d9_codes(real) == ["D9"]
    issue = [
        i
        for i in deterministic_checks([llm_claim(real, ["R5"])], [SAPROL], EMPTY)
        if i.code == "D9"
    ][0]
    assert "し" in issue.message and "分" in issue.message  # 어떤 글자인지 피드백에 담긴다


def test_d9_kana_is_always_rejected_even_if_the_evidence_has_it() -> None:
    with_kana = EvidenceItem(**{**SAPROL.model_dump(), "text": SAPROL.text + " ガ"})

    assert d9_codes("사프롤은 ガ 항목이다.", [with_kana]) == ["D9"]
    assert d9_codes("해당します.") == ["D9"]
    assert d9_codes("カタカナ") == ["D9"]


def test_d9_hanja_is_allowed_only_when_the_cited_evidence_has_the_same_character() -> None:
    with_hanja = EvidenceItem(**{**SAPROL.model_dump(), "text": SAPROL.text + " 柏"})

    assert d9_codes("사프롤은 柏 항목이다.", [with_hanja]) == []
    assert d9_codes("사프롤은 柏 항목이다.") == ["D9"]  # 근거 원문에 없으면 거부
    assert d9_codes("사프롤은 分 항목이다.", [with_hanja]) == ["D9"]  # 다른 한자


def test_d9_allows_greek_english_numbers_and_chemical_symbols() -> None:
    for text in [
        "α-비사보롤과 β-카로틴은 근거에 적힌 이름이다.",
        "CI 77891 Titanium Dioxide(TiO2)는 25%이다.",
        "pH 12.7 이하, 1,2-헥산다이올, 과산화물가 20mmol/L, CO₂ Fe³⁺ 「화장품 안전기준 등에 관한 규정」",
    ]:
        assert d9_codes(text) == [], text


def test_d9_does_not_apply_to_fixed_claims() -> None:
    fixed = Claim(text=SAPROL.text + " 分", polarity="caution", source_ids=["R5"], origin="fixed")

    assert [i.code for i in deterministic_checks([fixed], [SAPROL], EMPTY)] == []


# --- D10: 확정·조건부 근거를 "해당 가능성"으로 약하게 쓰지 못하게 -------------------------------

CONDITIONAL = EvidenceItem(
    id="R5",
    source_type="regulation",
    ingredient="m-아미노페놀",
    text="별표 1의 금지 항목에 해당한다. 조건부 금지이며 조건은 전성분표로 판단할 수 없다.",
    source_ref="고시 별표 1 #9",
    confidence="conditional",
)


def d10(claims: list[Claim]) -> list[int | None]:
    evidence = [POSSIBLE, CONFIRMED, CONDITIONAL, EVIDENCE[1]]
    return [i.claim_index for i in deterministic_checks(claims, evidence, EMPTY) if i.code == "D10"]


def test_d10_blocks_the_weakened_sentences_from_the_real_run() -> None:
    """dev 실행에서 verify의 LLM 검사를 통과해 최종 리포트에 남은 문장 형태."""
    real = llm_claim(
        "별표 2 비고에는 기타 제품에는 사용금지라고 적혀 있다. 해당 가능성이 있어 확인이 필요하다.",
        ["K1", "R4"],
    )
    conditional = llm_claim("이 항목에는 조건이 붙어 있어 해당할 가능성이 있다.", ["R5"])

    assert d10([real, conditional]) == [0, 1]


def test_d10_leaves_legitimate_uncertainty_and_possible_evidence_alone() -> None:
    limit = llm_claim("사용한도 1.0% 준수 여부는 확인이 필요하다.", ["R4"])
    undecided = llm_claim("조건 충족 여부는 전성분표로 확정할 수 없다.", ["R5"])
    possible = llm_claim("해당 가능성이 있어 확인이 필요하다.", ["R3"])
    mixed = llm_claim("해당 가능성이 있어 확인이 필요하다.", ["R3", "R4"])
    knowledge_only = llm_claim("해당 가능성이 있다.", ["K1"])
    fixed = Claim(text="해당 가능성이 있다.", polarity="caution", source_ids=["R4"], origin="fixed")

    assert d10([limit, undecided, possible, mixed, knowledge_only, fixed]) == []


# --- U10b: 빠진 증상 낱말 --------------------------------------------------------


def test_d7_catches_symptom_words() -> None:
    for word in [
        "발진", "두드러기", "가려움", "가렵다면", "따가움", "따갑다", "홍반", "부종", "진물",
        "수포", "물집", "염증", "발적", "증상", "지루성", "주사비", "로사세아", "피부암",
    ]:  # fmt: skip
        assert ("D7", 0) in codes([llm_claim(f"{word}에 관한 설명이다.", ["R1", "K1"])]), word


def test_d7_leaves_cosmetic_wording_alone() -> None:
    for text in [
        "피부 자극이 보고된 성분이다.",
        "잡티를 가려 주는 색소다.",
        "피부를 따뜻하게 느끼게 한다.",
    ]:
        assert ("D7", 0) not in codes([llm_claim(text, ["R1", "K1"])]), text


def test_guard_catches_general_wording_for_each_topic() -> None:
    cases = {
        "질환": [
            "뺨이 붉게 부어올랐어",
            "자꾸 가려운데 발라도 돼",
            "바르면 따가워요",
            "턱에 우둘투둘한 게 생겼어",
            "피부가 완전히 뒤집어졌어",
            "화상 입은 자리에 써도 되나",
            "피부과 다니는 중이야",
        ],
        "임신·수유": [
            "아이를 가진 지 석 달 됐어",
            "출산하고 나서 써도 되나",
            "임부가 발라도 되는지",
            "아기 젖 먹이는 중이야",
        ],
        "약물": [
            "당뇨약 드시는 어머니가 써도 되나",
            "먹는 약이 있는데 발라도 돼",
            "피임약이랑 같이 써도 돼",
            "로아큐탄 끊은 지 얼마 안 됐어",
            "감기 약을 먹고 있어",
        ],
    }
    for topic, questions in cases.items():
        for question in questions:
            assert topic in check_medical(question).topics, question


def test_guard_ignores_cosmetic_words_that_look_medical() -> None:
    for question in [
        "알레르기 유발성분이 들어 있어?",
        "이 둘 중에 뭐가 더 낫나요",
        "잡티를 잘 가려주는 쿠션이야?",
        "따뜻한 느낌이 나는 팩인가",
        "립 붓으로 발라도 돼",
        "예약하고 산 제품이야",
        "약산성 토너 먹어도 되는 성분이야?",
        "아기가 써도 되는 로션이야?",
    ]:
        assert not check_medical(question).medical, question


def test_guard_notices_and_disclaimer_use_polite_endings() -> None:
    from flipfact.agent.guardrails import COMMON_NOTICE, NOTICES
    from flipfact.agent.models import DISCLAIMER

    for text in [*NOTICES.values(), COMMON_NOTICE, DISCLAIMER]:
        sentences = [s for s in text.split(". ") if s]
        assert all(s.rstrip(".").endswith(("니다", "세요")) for s in sentences), text
