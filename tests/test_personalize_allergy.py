"""알레르기 판정 상태(found / uncertain / unrecognized / none) 테스트 (ADR-044 결정 15)."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from flipfact.normalize.models import MatchResult
from flipfact.personalize.allergy import (
    AllergyPolicy,
    SameIngredient,
    allergy_message,
    check_allergy,
)


@dataclass
class Tok:
    text: str
    match: MatchResult


def ok(raw: str, ingredient_id: str) -> MatchResult:
    return MatchResult(raw=raw, ingredient_id=ingredient_id, stage="exact", score=1.0)


def unsure(raw: str, ingredient_id: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
    return MatchResult(
        raw=raw,
        ingredient_id=ingredient_id,
        stage="fuzzy",
        score=0.85,
        is_uncertain=True,
        alternative_ids=alternatives,
    )


def lost(raw: str) -> MatchResult:
    return MatchResult(raw=raw, ingredient_id=None, stage="none", score=0.0)


class Fake:
    """입력 이름 → 정해 둔 매칭 결과. 모르는 이름은 못 찾음. 호출을 센다."""

    def __init__(self, table: dict[str, MatchResult]) -> None:
        self.table = table
        self.calls: list[str] = []

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        self.calls.append(raw)
        return self.table.get(raw, lost(raw))


LABEL = [
    Tok("정제수", ok("정제수", "water")),
    Tok("페녹시에탄올", ok("페녹시에탄올", "pe")),
    Tok("의심 토큰", unsure("의심 토큰", "t1", ("t2",))),
    Tok("읽지 못한 토큰", lost("읽지 못한 토큰")),
]


# ---- 1. 글자 비교는 무조건 found (기준선에서 찾던 사례가 그대로 found) ----


def test_letter_match_is_found_without_asking_the_normalizer() -> None:
    fake = Fake({})
    result = check_allergy("페녹시 에탄올", LABEL, fake)
    assert result.status == "found" and result.via == "letters"
    assert result.token_text == "페녹시에탄올"
    assert fake.calls == []  # 정규화기를 부르지 않는다


def test_letter_match_stays_found_even_if_the_normalizer_would_say_unrecognized() -> None:
    fake = Fake({"PHENOXYETHANOL": lost("PHENOXYETHANOL")})
    label = [Tok("Phenoxyethanol", lost("Phenoxyethanol"))]  # 성분표 토큰도 못 찾음 처리
    assert check_allergy("PHENOXYETHANOL", label, fake).status == "found"


# ---- 2. 입력을 성분으로 확인하지 못하면 unrecognized, 없음이라고 하지 않는다 ----


def test_unknown_input_is_unrecognized_not_none() -> None:
    result = check_allergy("모르는이름", LABEL, Fake({}))
    assert result.status == "unrecognized"


# ---- 3. 확정 입력 ----


def test_confirmed_input_matches_confirmed_token_by_ingredient_id() -> None:
    fake = Fake({"Phenoxyethanol": ok("Phenoxyethanol", "pe")})
    result = check_allergy("Phenoxyethanol", LABEL, fake)
    assert (result.status, result.via, result.token_text) == ("found", "id", "페녹시에탄올")


def test_confirmed_input_against_uncertain_token_is_uncertain_not_found() -> None:
    fake = Fake({"X": ok("X", "t1")})  # 불확실 토큰의 1순위와 같은 성분
    result = check_allergy("X", LABEL, fake)
    assert result.status == "uncertain" and result.token_text == "의심 토큰"


def test_alternative_ids_of_an_uncertain_token_count_only_when_the_policy_says_so() -> None:
    fake = Fake({"X": ok("X", "t2")})  # 불확실 토큰의 대안 후보
    assert check_allergy("X", LABEL, fake).status == "uncertain"
    off = AllergyPolicy(use_alternatives=False)
    assert check_allergy("X", LABEL, fake, policy=off).status == "none"


def test_none_means_a_confirmed_input_that_is_not_on_the_label() -> None:
    fake = Fake({"Glycerin": ok("Glycerin", "gly")})
    result = check_allergy("Glycerin", LABEL, fake)
    assert result.status == "none"
    assert result.unidentified_count == 1  # 성분으로 확인하지 못한 토큰 수


# ---- 같은 CAS ----


def test_same_cas_records_are_the_same_ingredient_only_when_the_function_says_so() -> None:
    fake = Fake({"Niacinamide": ok("Niacinamide", "d")})
    label = [Tok("니코틴아마이드", ok("니코틴아마이드", "e"))]
    assert check_allergy("Niacinamide", label, fake).status == "none"
    same = lambda a, b: a == b or {a, b} == {"d", "e"}  # noqa: E731
    assert check_allergy("Niacinamide", label, fake, same=same).status == "found"


# ---- 4. 불확실 입력 ----


def test_uncertain_input_is_uncertain_when_a_candidate_is_on_the_label() -> None:
    fake = Fake({"Y": unsure("Y", "pe", ("zz",))})
    assert check_allergy("Y", LABEL, fake).status == "uncertain"


def test_uncertain_input_without_overlap_is_unrecognized() -> None:
    fake = Fake({"Y": unsure("Y", "nope", ("also-nope",))})
    assert check_allergy("Y", LABEL, fake).status == "unrecognized"


def test_policy_can_force_every_uncertain_input_to_unrecognized() -> None:
    fake = Fake({"Y": unsure("Y", "pe")})
    forced = AllergyPolicy(input_uncertain="unrecognized")
    assert check_allergy("Y", LABEL, fake, policy=forced).status == "unrecognized"


def test_empty_allergy_name_is_rejected() -> None:
    with pytest.raises(ValueError):
        check_allergy("   ", LABEL, Fake({}))


# ---- 같은 성분 판정기 ----


def test_same_ingredient_reads_cas_from_the_database_and_human_equivalences(tmp_path: Path) -> None:
    path = tmp_path / "m.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(
        "create table ingredient_cas (ingredient_id text, cas_no text);"
        "insert into ingredient_cas values ('d','98-92-0'),('e','98-92-0'),('f','1-1-1');"
    )
    conn.commit()
    conn.close()
    with_cas = SameIngredient.from_db(path, use_cas=True)
    assert with_cas("d", "d") and with_cas("d", "e") and not with_cas("d", "f")
    assert not SameIngredient.from_db(path, use_cas=False)("d", "e")
    human = SameIngredient.from_db(path, use_cas=False, equivalences=[frozenset({"x", "y"})])
    assert human("x", "y") and human("y", "x") and not human("x", "z")


# ---- 화면 문구 (존댓말) ----


def sentences(text: str) -> list[str]:
    return [s.strip() for s in text.replace("다만 ", "").split(".") if s.strip()]


def test_messages_are_polite_and_name_the_allergy() -> None:
    fake = Fake(
        {
            "Phenoxyethanol": ok("Phenoxyethanol", "pe"),
            "X": ok("X", "t1"),
            "Glycerin": ok("Glycerin", "g"),
        }
    )
    results = [
        check_allergy("페녹시에탄올", LABEL, fake),  # 글자 같음
        check_allergy("Phenoxyethanol", LABEL, fake),  # 별칭·영문명
        check_allergy("X", LABEL, fake),  # uncertain
        check_allergy("모르는이름", LABEL, fake),  # unrecognized
        check_allergy("Glycerin", LABEL, fake),  # none
    ]
    messages = [allergy_message(r) for r in results]
    for result, message in zip(results, messages, strict=True):
        assert result.allergy in message
        assert message.endswith(("니다.", "하세요."))
    assert "성분표의 '페녹시에탄올'와(과) 같은 성분입니다" in messages[1]
    assert "직접 확인하세요" in messages[2] and "직접 확인하세요" in messages[3]
    assert "확인되지 않았습니다" in messages[4]
    assert "1개" in messages[4]  # 확인하지 못한 항목 개수


def test_none_message_omits_the_count_sentence_when_every_token_was_identified() -> None:
    label = [Tok("정제수", ok("정제수", "water"))]
    fake = Fake({"Glycerin": ok("Glycerin", "g")})
    message = allergy_message(check_allergy("Glycerin", label, fake))
    assert "개 있어" not in message and message.endswith("습니다.")
