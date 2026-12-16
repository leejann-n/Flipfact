"""근거 텍스트와 고정 섹션이 담는 정보(확신도·연결 방식·별표 2 분류·한도 표시·비고). LLM 없음."""

from flipfact.agent.evidence import build_evidence, confidence_of
from flipfact.analyze import analyze_text, format_analysis
from flipfact.normalize.models import MatchResult
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.display import annex_label, display_limit
from flipfact.regulation.index import RuleRecord


def rule(rule_id: str, annex: int, category: str, name: str, **kw) -> RuleRecord:  # type: ignore[no-untyped-def]
    return RuleRecord(
        id=rule_id,
        source_id=f"고시 별표 {annex} #1",
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=annex,
        category=category,
        seq=1,
        name=name,
        **kw,
    )


RULES = [
    rule(
        "a2-uv",
        2,
        "자외선 차단",
        "티타늄디옥사이드",
        limit_raw="25%",
    ),
    rule(
        "a2-h2o2",
        2,
        "기타",
        "과산화수소 및 과산화수소 생성물질",
        limit_raw=".두발용 제품류에 과산화수소로서 3%\n.손톱경화용 제품에 과산화수소로서 2%",
        note_raw="기타 제품에는 사용금지",
    ),
    rule("a1-meoh", 1, "", "메탄올(에탄올 및 이소프로필알콜의 변성제로서만 알콜 중 5%까지 사용)"),
]


class Normalizer:
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        return MatchResult(raw=raw, ingredient_id=None, stage="none", score=0.0)


def analysis_of(text: str):  # type: ignore[no-untyped-def]
    return analyze_text(text, Normalizer(), RuleChecker(RULES))


def test_display_limit_cleans_marks_and_line_breaks_but_not_the_source() -> None:
    raw = ".두발용 제품류에 과산화수소로서 3%\n.손톱경화용 제품에 과산화수소로서 2%"

    assert (
        display_limit(raw)
        == "두발용 제품류에 과산화수소로서 3% / 손톱경화용 제품에 과산화수소로서 2%"
    )
    assert display_limit("1.0%") == "1.0%"
    assert raw.startswith(".")  # 원문은 그대로


def test_annex_label_shows_the_annex_2_category_only() -> None:
    assert annex_label(2, "자외선 차단") == "별표 2(자외선 차단)"
    assert annex_label(1, "") == "별표 1"


def test_evidence_text_has_category_match_route_and_confidence() -> None:
    analysis = analysis_of("티타늄디옥사이드, 메탄올")

    uv, meoh = build_evidence(analysis)

    assert "별표 2(자외선 차단)의 제한 항목 '티타늄디옥사이드'" in uv.text
    assert "연결 방식: 성분표의 이름이 별표 항목 이름과 일치" in uv.text
    assert uv.confidence == "confirmed"
    assert meoh.confidence == "conditional"  # 이름에 조건이 붙은 별표 1 항목


def test_synonym_match_is_possible_and_says_how_it_matched() -> None:
    checker = RuleChecker(
        RULES,
        master_synonyms={"i2": ["과산화수소 및 과산화수소 생성물질"]},
        master_names={"i2": "과산화수소"},
    )
    matched = MatchResult(raw="하이드로젠퍼옥사이드", ingredient_id="i2", stage="exact", score=1.0)

    class Fixed:
        def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
            return matched

    analysis = analyze_text("하이드로젠퍼옥사이드", Fixed(), checker)
    (item,) = build_evidence(analysis)

    assert item.confidence == "possible"
    assert "해당 가능성(확인 필요)" in item.text
    assert "성분 마스터의 이명·영문명이 별표 항목 이름과 일치" in item.text
    assert "두발용 제품류에 과산화수소로서 3% / 손톱경화용" in item.text  # 줄머리 점 없음
    assert "비고: 기타 제품에는 사용금지" in item.text
    assert confidence_of(analysis.tokens[0].check.violations[0]) == "possible"


def test_fixed_section_shows_category_clean_limit_and_remark_always() -> None:
    checker = RuleChecker(RULES)
    analysis = analyze_text(
        "티타늄디옥사이드, 과산화수소 및 과산화수소 생성물질", Normalizer(), checker
    )

    text = format_analysis(analysis)

    assert "제한(별표 2·자외선 차단) 티타늄디옥사이드" in text
    assert "제한(별표 2·기타) 과산화수소 및 과산화수소 생성물질" in text
    assert (
        "사용한도: 두발용 제품류에 과산화수소로서 3% / 손톱경화용 제품에 과산화수소로서 2%" in text
    )
    assert (
        "    비고: 기타 제품에는 사용금지" in text
    )  # 지식이 없어도 비고는 고정 섹션에 항상 나온다
    assert "사용한도: ." not in text


def test_rule_ingredient_map_reads_rule_ids_from_knowledge_locators(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from flipfact.rag.knowledge import load_knowledge, rule_ingredient_map

    (tmp_path / "i1.yaml").write_text(
        """\
ingredient_id: i1
name_ko: 페녹시에탄올
sections:
  regulation:
    - text: 페녹시에탄올의 사용한도는 1.0%이다.
      source_url: https://law.example.kr/x
      source_title: 고시
      accessed: 2026-12-15
      evidence_locator: '고시 별표 2 보존제 #50 [rule:a2-보존제-0050]'
""",
        encoding="utf-8",
    )

    assert rule_ingredient_map(load_knowledge(tmp_path)) == {"a2-보존제-0050": "i1"}
