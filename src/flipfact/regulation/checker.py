"""금지·제한 성분 검사. **LLM을 쓰지 않는 결정적 규칙**이다.

입력은 파싱된 원문 토큰이다. 성분 마스터를 거치지 않고 별표의 이름·CAS로 직접 판정한다(별표→마스터
연결률이 20.2%라 마스터 경유는 금지 성분을 놓친다). 정규화 결과는 보조 경로(마스터 CAS)로만 쓴다.

경로와 상태
- confirmed: 별표 이름(전체·괄호 앞·괄호 안·예시·화학물질명·군 어간)이나 CAS가 일치,
  또는 확실한 정규화 결과의 마스터 CAS가 별표 CAS와 일치.
- possible: 계열명(`rose ketones`), 염류 형태(`소듐 X`가 `X 및 그 염류`에 해당할 가능성),
  불확실한 정규화 결과의 CAS 일치, 마스터 이명·영문명으로 닿은 별표 항목(`master_synonym`).
  확정이 아니므로 사람이 확인해야 한다.
- conditional: 별표 1의 조건부 금지 항목(과산화물가·아민 함량 등 조건)에 해당한다. 조건을 전성분표로
  알 수 없어 "확인된 금지"로 말하지 않는다. (`conditions.py`)
- no_hit: 별표에서 찾지 못했다. **안전하다는 뜻이 아니다**(처음 보는 표기는 놓친다).
- out_of_scope: 색소로 보이는 표기를 별표에서 못 찾았다. 별표 1·2 검사 범위 밖이다. (`scope.py`)
- unchecked: 검사하지 못했다. 파서가 자르지 못한 토큰, 또는 `ignore` 정책에서 불확실한 정규화 결과
  때문에 판정하지 못한 토큰(후보 이름을 참고용으로 함께 보고한다, ADR-012).

재현율을 보장하는 범위는 "별표 이름·CAS·계열 표·염류 정의로 닿는 표기"까지다(ADR-014). 별표의 CAS는
대표 예시라 다른 번호의 화학물질도 해당될 수 있다(별표 유의사항).
"""

from collections.abc import Mapping, Sequence
from typing import Literal

from flipfact.config import RULE_ALIAS_MIN_KEY_LENGTH
from flipfact.regulation.conditions import prohibition_condition
from flipfact.regulation.families import FamilyTable
from flipfact.regulation.index import NameHit, RuleIndex, RuleRecord
from flipfact.regulation.keys import extract_cas_numbers, variant_key
from flipfact.regulation.models import (
    CheckReport,
    MatchedBy,
    TokenInput,
    TokenResult,
    TokenStatus,
    Violation,
)
from flipfact.regulation.name_match import strip_trailing_parenthesis
from flipfact.regulation.scope import OUT_OF_SCOPE_NOTE, is_color_additive

# ADR-012 결정: 기본은 `ignore`. 불확실한 정규화 결과는 규정 판정에 쓰지 않고, 이름·CAS로도
# 못 찾았으면 "검사하지 못한 토큰"(unchecked)으로 후보 이름과 함께 보고한다. 조용히 버리지 않는다.
# `flag`는 불확실한 결과도 possible로 판정에 쓰는 비교용 정책이다.
UncertainPolicy = Literal["flag", "ignore"]
UNCERTAIN_REASON = "정규화 결과가 불확실해 규정 판정에 쓰지 않았다"
RESTRICTED_NOTE = (
    "사용 제한 항목이며 함량은 전성분표로 확인할 수 없어 한도 준수 여부는 판단하지 못한다."
)
SYNONYM_NOTE = "성분 마스터의 이명·영문명으로 찾은 항목이라 같은 성분인지 확인이 필요하다."
_MULTIPLIERS = (
    "",
    "모노",
    "다이",
    "트라이",
    "디",
    "트리",
)  # `다이소듐`처럼 염 단어 앞의 개수 접두사
_STATUS_RANK = {"confirmed": 0, "possible": 1}


class RuleChecker:
    def __init__(
        self,
        rules: Sequence[RuleRecord],
        *,
        families: FamilyTable | None = None,
        salt_words: Sequence[str] = (),
        master_cas: Mapping[str, Sequence[str]] | None = None,
        master_names: Mapping[str, str] | None = None,
        master_synonyms: Mapping[str, Sequence[str]] | None = None,
        uncertain_matches: UncertainPolicy = "ignore",
    ) -> None:
        self.index = RuleIndex(rules)
        self._families = families
        # 접두사를 붙인 뒤에 키로 바꾼다. 키 변환이 글자 경계를 넘어 일어나기 때문이다
        # (`다이소듐`의 `이소`가 `아이소`로 바뀌어 `다아이소듐`이 된다).
        self._salt_prefixes = sorted(
            {variant_key(m + w) for w in salt_words for m in _MULTIPLIERS},
            key=lambda k: (-len(k), k),
        )
        self._salt_suffixes = sorted(
            {variant_key(w) for w in salt_words}, key=lambda k: (-len(k), k)
        )
        self._master_cas = master_cas or {}
        self._master_names = master_names or {}
        self._master_synonyms = master_synonyms or {}
        self._uncertain_matches = uncertain_matches

    def check(self, tokens: Sequence[TokenInput]) -> CheckReport:
        return CheckReport(tokens=[self._check_token(token) for token in tokens])

    def _check_token(self, token: TokenInput) -> TokenResult:
        if token.parse_error:
            return TokenResult(raw=token.raw, status="unchecked", reason="parse_error")
        found: dict[str, Violation] = {}
        for violation in self._candidates(token):
            best = found.get(violation.rule_id)
            if best is None or _STATUS_RANK[violation.status] < _STATUS_RANK[best.status]:
                found[violation.rule_id] = violation
        violations = sorted(found.values(), key=lambda v: (v.annex, v.rule_id))
        if not violations:
            skipped = self._skipped_uncertain(token)
            if skipped is not None:
                return skipped
            if is_color_additive(token.raw):
                return TokenResult(raw=token.raw, status="out_of_scope", reason=OUT_OF_SCOPE_NOTE)
            return TokenResult(
                raw=token.raw,
                status="no_hit",
                reason="별표에서 찾지 못함",
                identified=_identified(token),
            )
        return TokenResult(raw=token.raw, status=_token_status(violations), violations=violations)

    def _skipped_uncertain(self, token: TokenInput) -> TokenResult | None:
        """`ignore` 정책에서 불확실한 정규화 때문에 판정하지 못한 토큰을 후보와 함께 보고한다."""
        match = token.match
        if (
            self._uncertain_matches != "ignore"
            or match is None
            or match.ingredient_id is None
            or not match.is_uncertain
        ):
            return None
        names = [
            self._master_names.get(i, i) for i in (match.ingredient_id, *match.alternative_ids)
        ]
        return TokenResult(
            raw=token.raw,
            status="unchecked",
            reason=UNCERTAIN_REASON,
            candidates=list(dict.fromkeys(names)),
        )

    def _candidates(self, token: TokenInput) -> list[Violation]:
        out: list[Violation] = []
        out += self._by_name(token.raw)
        out += self._by_cas_in_text(token.raw)
        out += self._by_normalization(token)
        out += self._by_family(token.raw)
        out += self._by_salt(token.raw)
        return out

    # ---- 경로 ----
    def _by_name(self, raw: str) -> list[Violation]:
        # 같은 성분의 다른 식별자가 괄호로 붙은 표기(`티타늄디옥사이드 (CI 77891)`)도 찾는다.
        texts = list(dict.fromkeys([raw, strip_trailing_parenthesis(raw).strip()]))
        return [
            self._from_hit(hit, text)
            for text in texts
            if text
            for hit in self.index.lookup_name(text)
        ]

    def _from_hit(
        self,
        hit: NameHit,
        text: str,
        *,
        status: Literal["confirmed", "possible"] = "confirmed",
        route: MatchedBy | None = None,
        uncertainty: str | None = None,
    ) -> Violation:
        matched_by: MatchedBy = route or ("group_stem" if hit.via == "group_stem" else "name")
        return self._violation(
            hit.rule_id, status, matched_by, f"{hit.via}({hit.level}) `{text}`", uncertainty
        )

    def _by_cas_in_text(self, raw: str) -> list[Violation]:
        return [
            self._violation(rule_id, "confirmed", "cas", f"CAS {cas}")
            for cas in extract_cas_numbers(raw)
            for rule_id in self.index.lookup_cas(cas)
        ]

    def _by_normalization(self, token: TokenInput) -> list[Violation]:
        match = token.match
        if match is None or match.ingredient_id is None:
            return []
        uncertain = match.is_uncertain
        if uncertain and self._uncertain_matches == "ignore":
            return []
        out = []
        ids = [(match.ingredient_id, uncertain), *((alt, True) for alt in match.alternative_ids)]
        for ingredient_id, is_uncertain in ids:
            if is_uncertain and self._uncertain_matches == "ignore":
                continue
            note = "정규화 결과가 불확실해 다른 성분일 수 있다." if is_uncertain else None
            status: Literal["confirmed", "possible"] = "possible" if is_uncertain else "confirmed"
            # 영문 INCI처럼 별표와 표기가 다른 토큰은 마스터 표준명으로 별표 이름을 찾는다.
            master_name = self._master_names.get(ingredient_id)
            if master_name:
                out += [
                    self._from_hit(
                        hit,
                        master_name,
                        status=status,
                        route="normalization_name",
                        uncertainty=note,
                    )
                    for hit in self.index.lookup_name(master_name)
                ]
            # 마스터 이명·영문명(INCI)으로도 별표 이름을 찾는다. 마스터 자료를 한 번 더 거치므로
            # 정규화가 확실해도 확정(confirmed)으로 올리지 않는다(마스터 오류가 그대로 옮겨온다).
            out += [
                self._from_hit(
                    hit,
                    synonym,
                    status="possible",
                    route="master_synonym",
                    uncertainty=note or SYNONYM_NOTE,
                )
                for synonym in self._master_synonyms.get(ingredient_id, ())
                for hit in self.index.lookup_name(synonym)
            ]
            for cas in self._master_cas.get(ingredient_id, ()):
                for rule_id in self.index.lookup_cas(cas):
                    out.append(
                        self._violation(
                            rule_id,
                            status,
                            "normalization_cas",
                            f"마스터 {ingredient_id}의 CAS {cas}",
                            note,
                        )
                    )
        return out

    def _by_family(self, raw: str) -> list[Violation]:
        family = self._families.lookup(raw) if self._families else None
        if family is None:
            return []
        note = "계열명이라 어느 성분인지 알 수 없다. 계열의 모든 규칙을 후보로 보인다."
        return [
            self._violation(rule_id, "possible", "family", f"계열명 `{family.alias}`", note)
            for rule_id in family.rule_ids
        ]

    def _by_salt(self, raw: str) -> list[Violation]:
        key = variant_key(raw)
        out = []
        for stem in self._salt_stems(key):
            for rule_id in self.index.lookup_group_stem(stem):
                out.append(
                    self._violation(
                        rule_id,
                        "possible",
                        "group_salt",
                        f"염 단어를 뗀 `{stem}`",
                        "별표의 `및 그 염류` 항목에 해당하는 염 형태로 보이나 확정하지 못했다.",
                    )
                )
        return out

    def _salt_stems(self, key: str) -> set[str]:
        """염 단어(양이온·음이온)를 앞이나 뒤에서 한두 번 떼어 낸 어간 집합."""
        stems: set[str] = set()
        frontier = {key}
        for _ in range(2):
            next_frontier: set[str] = set()
            for current in frontier:
                for rest in _strip_salt(current, self._salt_prefixes, self._salt_suffixes):
                    if len(rest) >= RULE_ALIAS_MIN_KEY_LENGTH:
                        next_frontier.add(rest)
            stems |= next_frontier
            frontier = next_frontier
        return stems

    # ---- 결과 만들기 ----
    def _violation(
        self,
        rule_id: str,
        status: Literal["confirmed", "possible"],
        matched_by: MatchedBy,
        detail: str,
        uncertainty: str | None = None,
    ) -> Violation:
        rule = self.index.rules[rule_id]
        notes = [n for n in (uncertainty, RESTRICTED_NOTE if rule.annex == 2 else None) if n]
        condition_text = prohibition_condition(rule)
        return Violation(
            type="prohibited" if rule.annex == 1 else "restricted",
            status=status,
            conditional=condition_text is not None,
            condition_text=condition_text,
            matched_by=matched_by,
            matched_detail=detail,
            rule_id=rule.id,
            rule_name=rule.name,
            limit_raw=rule.limit_raw,
            limit_percent=rule.limit_percent,
            condition=rule.note_raw,
            footnotes=tuple(rule.footnote_texts),
            uncertainty=" ".join(notes) or None,
            source_id=rule.source_id,
            law_name=rule.law_name,
            notice_no=rule.notice_no,
            effective_date=rule.effective_date,
            annex=rule.annex,
            category=rule.category,
        )


def _token_status(violations: Sequence[Violation]) -> TokenStatus:
    """토큰 상태. 확정된 항목 중 조건 없는 것이 하나라도 있으면 confirmed다.
    확정된 항목이 전부 조건부 금지면 conditional, 확정된 항목이 없으면 possible이다."""
    confirmed = [v for v in violations if v.status == "confirmed"]
    if any(not v.conditional for v in confirmed):
        return "confirmed"
    return "conditional" if confirmed else "possible"


def _strip_salt(key: str, prefixes: Sequence[str], suffixes: Sequence[str]) -> list[str]:
    """키 앞(개수 접두사를 붙인 형태)이나 뒤에서 염 단어를 뗀 나머지들."""
    rests = [key[len(p) :] for p in prefixes if key.startswith(p) and len(key) > len(p)]
    rests += [key[: -len(s)] for s in suffixes if key.endswith(s) and len(key) > len(s)]
    return rests


def _identified(token: TokenInput) -> bool | None:
    if token.match is None:
        return None
    return token.match.ingredient_id is not None
