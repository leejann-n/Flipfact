"""저장소의 규칙·통념 파일이 검수한 내용 그대로인지 고정한다 (ADR-045, 사용자 검수 2026-12-23)."""

import pytest

from flipfact import config
from flipfact.personalize.rules_loader import load_myths, load_rules

RULES = load_rules(config.ROUTINE_RULES_PATH)
BY_ID = {r.id: r for r in RULES.rules}

STRENGTHS = {
    "aha_sunscreen": "caution",
    "depilatory_antiperspirant": "caution",  # 사용 간격 안내라 금지가 아니다 (결정 13)
    "depilatory_soap": "caution",
    "deodorant_after_hair_removal": "prohibit",
    "hair_dye_perm": "prohibit",
    "bleach_perm": "prohibit",
    "retinol_exfoliation": "caution",
}


def test_rule_ids_and_strengths() -> None:
    assert {r.id: r.strength for r in RULES.rules} == STRENGTHS


def test_reviewed_sentences() -> None:
    aha = BY_ID["aha_sunscreen"]
    assert f"{aha.summary} {aha.condition_note}" == (
        "AHA가 든 제품(씻어내는 제품·두발용 제품 제외)은 햇빛에 피부가 민감해질 수 있어 "
        "자외선 차단제를 함께 쓰라는 주의 문구가 있습니다. "
        "AHA가 0.5% 이하인 제품은 해당하지 않으며, 농도는 성분표로 알 수 없습니다."
    )
    assert BY_ID["depilatory_antiperspirant"].summary == (
        "제모제를 쓴 뒤에는 24시간이 지나서 땀발생억제제·향수·수렴로션을 쓰라는 문구가 있습니다."
    )
    assert "여드름이 생길 수 있다" in BY_ID["retinol_exfoliation"].summary


def test_group_members() -> None:
    assert {g.id: [m.name for m in g.members] for g in RULES.groups} == {
        "aha": [
            "글라이콜릭애씨드",
            "락틱애씨드",
            "하이드록시카프릴릭애씨드",
            "하이드록시카프릭애씨드",
            "말릭애씨드",
            "타타릭애씨드",
        ],
        "bha": ["살리실릭애씨드"],
        "retinol": ["레티놀"],
        "vitamin_c": ["아스코빅애씨드"],
        "niacinamide": ["나이아신아마이드"],
    }


def test_myths() -> None:
    myths = load_myths(config.MYTH_CHECKS_PATH, {g.id for g in RULES.groups})
    assert [m.id for m in myths] == [
        "vitamin_c_retinol",
        "vitamin_c_niacinamide",
        "vitamin_c_morning",
    ]
    assert all(m.searched and str(m.checked_on) == "2026-12-23" for m in myths)


@pytest.mark.skipif(not config.DB_PATH.exists(), reason="성분 DB가 없다")
def test_group_members_resolve() -> None:
    from flipfact.normalize.exact import ExactMatcher
    from flipfact.normalize.master import MasterTable

    matcher = ExactMatcher(MasterTable())
    for group in RULES.groups:
        for member in group.members:
            found = matcher.match(member.name)
            assert found is not None and not found.is_uncertain, member.name
