"""색소 표기 판별과 조건부 금지 판별 테스트."""

import pytest

from flipfact.regulation.conditions import prohibition_condition
from flipfact.regulation.index import RuleRecord
from flipfact.regulation.scope import is_color_additive


@pytest.mark.parametrize(
    "raw", ["황색4호", "황색 5호", "적색 102호", "청색1호", "CI 42090", "Cl 15985"]
)
def test_color_additive_forms(raw: str) -> None:
    assert is_color_additive(raw)


@pytest.mark.parametrize(
    "raw", ["정제수", "황색4호가 들어간 크림", "CI 77891 티타늄", "소듐하이알루로네이트"]
)
def test_non_color_forms(raw: str) -> None:
    assert not is_color_additive(raw)


def make(name: str, annex: int = 1, **kwargs) -> RuleRecord:  # type: ignore[no-untyped-def]
    return RuleRecord(
        id="r",
        source_id="s",
        law_name="l",
        notice_no="n",
        effective_date="2026-03-18",
        annex=annex,
        category="",
        seq=1,
        name=name,
        name_lines=[name],
        **kwargs,
    )


def test_condition_cues_in_name_and_footnote() -> None:
    assert "과산화물가" in (
        prohibition_condition(make("과산화물가가 10mmol/L을 초과하는 d-리모넨")) or ""
    )
    assert prohibition_condition(make("2급 아민함량이 0.5%를 초과하는 모노알칸올아민 및 그 염류"))
    assert prohibition_condition(make("메탄올", footnote_texts=["기준에 적합하면 제외"]))
    assert prohibition_condition(make("메탄올")) is None
    assert prohibition_condition(make("과산화물가가 10mmol/L을 초과하는 X", annex=2)) is None


def test_restriction_inside_the_name_makes_it_conditional() -> None:
    """이름에 사용 범위 조건("~로서만", "~까지 사용")이 붙은 별표 1 항목은 조건부 금지다.

    실제 출력 첫 검토에서 메탄올(0277)이 확정 금지로 나오는데 설명 문장은 "5%까지만 사용 가능"으로
    써서 어긋났다. 낱말 규칙(`CONDITION_CUES`)에 이 표현이 없던 것이 원인이다.
    """
    name = "메탄올(에탄올 및 이소프로필알콜의 변성제로서만 알콜 중 5%까지 사용)"

    assert prohibition_condition(make(name)) == name
    assert prohibition_condition(make("에탄올 중 3%까지 사용하는 X"))  # "까지 사용" 단독
    assert prohibition_condition(make("변성제로서만 쓰는 X"))  # "로서만" 단독
    assert prohibition_condition(make("메탄올")) is None  # 조건 표현이 없으면 그대로 확정 금지
    # 범위를 한정하는 이름은 조건이 아니다
    assert prohibition_condition(make("옥시염화비스머스 이외의 비스머스화합물")) is None
