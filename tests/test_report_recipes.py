# ruff: noqa: E501  (한국어 설명 줄 길이)
"""리포트 케이스 레시피(순수 함수) 테스트. 가짜 규칙만 쓰고 DB·LLM은 필요 없다."""

import pytest

from flipfact.eval.report_cases import ExpectedHit
from flipfact.eval.report_recipes import (
    KIND_PLAN,
    Candidate,
    annex_candidates,
    assemble_cases,
    color_candidates,
    is_simple_name,
    legacy_spelling,
    salt_candidates,
    split_pool,
)
from flipfact.regulation.index import RuleRecord


def rule(seq: int, name: str, annex: int = 1, footnotes: tuple[str, ...] = ()) -> RuleRecord:
    return RuleRecord(
        id=f"a{annex}-{seq}",
        source_id=f"고시 별표 {annex} #{seq}",
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=annex,
        category="보존제" if annex == 2 else "",
        seq=seq,
        name=name,
        footnote_texts=footnotes,
    )


RULES = [
    rule(1, "메타놀물질"),
    rule(2, "산화제", footnotes=("과산화물가가 10mmol/L을 초과하는 것에 한함",)),
    rule(3, "양쪽성분", footnotes=("아민 함량이 5%를 초과하는 것에 한함",)),
    rule(4, "양쪽성분", annex=2),
    rule(5, "페녹시물질", annex=2),
    rule(6, "구아닌염 및 그 염류"),
    rule(7, "너무긴이름\n줄바꿈", annex=2),
    rule(8, "괄호(설명) 이름"),
]


def test_simple_name_rejects_notation_that_cannot_be_written_as_one_token() -> None:
    assert is_simple_name("페녹시에탄올")
    for bad in ["괄호(설명)", "a, b", "줄\n바꿈", "x", "이름 및 그 염류"]:
        assert not is_simple_name(bad), bad


def test_expected_hits_come_from_exact_name_lookup_in_the_annex() -> None:
    by_text = {c.text: c for c in annex_candidates(RULES)}

    assert by_text["메타놀물질"].status == "confirmed"
    assert by_text["산화제"].status == "conditional"
    assert by_text["산화제"].hits[0].confidence == "conditional"
    both = by_text["양쪽성분"]  # 조건부(별표 1) + 제한(별표 2) → 조건 없는 확정이 있으니 confirmed
    assert {(h.source_id, h.confidence) for h in both.hits} == {
        ("고시 별표 1 #3", "conditional"),
        ("고시 별표 2 #4", "confirmed"),
    }
    assert both.status == "confirmed"
    assert "괄호(설명) 이름" not in by_text and "너무긴이름\n줄바꿈" not in by_text


def test_candidates_are_pooled_by_annex_and_condition() -> None:
    pools = {c.text: c.pool for c in annex_candidates(RULES)}

    assert pools["메타놀물질"] == "prohibited"
    assert pools["산화제"] == "conditional"
    assert pools["페녹시물질"] == "restricted"


def test_salt_candidates_declare_a_possible_hit_on_the_salts_rule() -> None:
    [salt] = salt_candidates(RULES)

    assert salt.text == "소듐구아닌염"
    assert salt.status == "possible"
    assert [(h.source_id, h.confidence) for h in salt.hits] == [("고시 별표 1 #6", "possible")]


def test_colors_are_out_of_scope_with_no_hits() -> None:
    colors = color_candidates()

    assert len(colors) >= 6
    assert all(c.status == "out_of_scope" and not c.hits for c in colors)


def test_legacy_spelling_replaces_only_the_cation_prefix() -> None:
    assert legacy_spelling("소듐라우레스설페이트") == "나트륨라우레스설페이트"
    assert legacy_spelling("포타슘올레이트") == "칼륨올레이트"
    assert legacy_spelling("글리세린") is None


def test_split_pool_is_disjoint_and_seeded() -> None:
    pool = [Candidate(f"t{i}", "p", "no_hit") for i in range(20)]

    dev, test = split_pool(pool, seed=1)
    again = split_pool(pool, seed=1)

    assert {c.text for c in dev} & {c.text for c in test} == set()
    assert len(dev) == 12 and len(test) == 8
    assert (dev, test) == again
    assert split_pool(pool, seed=2) != (dev, test)


def fake_pools(n: int = 20) -> dict[str, dict[str, list[Candidate]]]:
    """분할마다 서로 다른 토큰을 가진 가짜 풀."""
    out: dict[str, dict[str, list[Candidate]]] = {}
    for name, status in [
        ("restricted", "confirmed"),
        ("prohibited", "confirmed"),
        ("k", "confirmed"),
        ("conditional", "conditional"),
        ("salt", "possible"),
        ("family", "possible"),
        ("color", "out_of_scope"),
        ("legacy", "unchecked"),
    ]:
        hits = (
            ()
            if status in ("out_of_scope", "unchecked")
            else (ExpectedHit(source_id="x", confidence=status),)
        )
        out[name] = {
            split: [
                Candidate(f"{name}-{split}-{i}", name, status, hits)  # type: ignore[arg-type]
                for i in range(1 if name == "family" else n)
            ]
            for split in ("dev", "test")
        }
    return out


FILLERS = [f"채움{i}" for i in range(30)]


def test_assembled_cases_follow_the_kind_plan() -> None:
    cases = assemble_cases(fake_pools(), FILLERS, seed=3)

    assert len(cases) == sum(d + t for d, t in KIND_PLAN.values()) == 30
    for kind, (dev, test) in KIND_PLAN.items():
        ids = [c.id for c in cases if c.kind == kind]
        assert sum(i.startswith("dev-") for i in ids) == dev, kind
        assert sum(i.startswith("test-") for i in ids) == test, kind
    assert len({c.id for c in cases}) == len(cases)


def test_every_declared_token_appears_in_the_ingredient_text() -> None:
    for case in assemble_cases(fake_pools(), FILLERS, seed=3):
        for token in case.expected_tokens:
            assert token.token in case.ingredients_text, (case.id, token.token)


def test_regulated_tokens_are_not_shared_between_splits() -> None:
    cases = assemble_cases(fake_pools(), FILLERS, seed=3)
    used: dict[str, set[str]] = {"dev": set(), "test": set()}
    for case in cases:
        used[case.id.split("-")[0]] |= {
            e.token for e in case.expected_tokens if e.status != "no_hit"
        }

    assert used["dev"] & used["test"] == set()


def test_medical_questions_declare_the_guard_and_lookalikes_do_not() -> None:
    cases = [c for c in assemble_cases(fake_pools(), FILLERS, seed=3) if c.kind == "medical_guard"]

    assert sum(c.expected_guard for c in cases) == 3
    assert sum(not c.expected_guard for c in cases) == 2
    assert all(c.question for c in cases)


def test_control_cases_have_no_regulated_tokens() -> None:
    cases = [c for c in assemble_cases(fake_pools(), FILLERS, seed=3) if c.note == "control"]

    assert len(cases) == 2
    assert all(e.status == "no_hit" for c in cases for e in c.expected_tokens)


def test_assembly_is_deterministic() -> None:
    first = assemble_cases(fake_pools(), FILLERS, seed=3)
    assert first == assemble_cases(fake_pools(), FILLERS, seed=3)


def test_running_out_of_candidates_is_an_error_not_a_silent_reuse() -> None:
    pools = fake_pools()
    pools["salt"]["dev"] = pools["salt"]["dev"][:1]

    with pytest.raises(ValueError, match="salt"):
        assemble_cases(pools, FILLERS, seed=3)


def test_condition_written_after_the_name_is_reached_by_the_base_name() -> None:
    """성분표는 '메타놀(변성제로서만 …)'이 아니라 '메타놀'이라고 쓴다. 같은 앞 이름의 항목이 모두 해당한다."""
    rules = [
        rule(1, "메타놀(변성제로서만 알콜 중 5%까지 사용)"),
        rule(2, "벤젠류"),
        rule(3, "벤젠류(기타 설명)", annex=2),
    ]

    by_text = {c.text: c for c in annex_candidates(rules)}

    assert by_text["메타놀"].status == "conditional" and by_text["메타놀"].pool == "conditional"
    assert [h.source_id for h in by_text["벤젠류"].hits] == ["고시 별표 1 #2", "고시 별표 2 #3"]
