# ruff: noqa: E501  (한국어 설명 줄 길이)
"""verify 노드: 결정적 검사를 먼저 하고, 통과한 문장만 LLM 검사로 넘긴다.

결정적 검사 (모두 LLM 없이, 같은 입력이면 같은 결과):
- D1 source_id가 하나도 없는 문장
- D2 근거 목록에 없는 source_id를 인용한 문장 (환각 id)
- D3 규정 근거(R*)가 어떤 문장에도 인용되지 않음 (위반 누락, 문장 단위가 아니라 전체 문제)
- D4 검사하지 못한 토큰(후보는 참고일 뿐)을 규정 판단처럼 언급한 문장 (ADR-012)
- D5 안전 단정 문구 ("안전하다", "금지 성분이 없다" 등)와 **사용한도를 허용처럼 쓴 표현**("까지 사용할 수 있다",
  "사용 가능" 등. 근거는 "사용한도"이지 허용이 아니다) — **LLM이 쓴 문장에만** 적용한다.
  코드가 조립하는 고정 섹션의 "확인된 금지·제한 성분 토큰 N개, 검사하지 못한 토큰 N개" 요약은 대상이 아니다.
- D6 문장의 숫자가 인용한 근거에 없음
- D7 의료 문구 (진단·치료·임신·수유·약물)
- D8 "해당 가능성(possible)" 규정 근거를 인용한 문장에 확인 필요 표현이 없음 (가능성을 확정처럼 쓰는 것을 막는다)
- D9 문장에 다른 언어가 섞임: 히라가나·가타카나는 무조건 거부, 한자는 인용한 근거 원문에 같은 글자가
  있을 때만 허용한다. 그리스 문자, 영문, 숫자, 화학 기호는 허용한다. (LLM 문장에만 적용)
- D10 확정·조건부 규정 근거만 인용한 문장을 "해당 가능성"으로 약하게 씀 (D8의 반대 방향. dev에서 발견, ADR-026)
LLM 검사: 위를 통과한 문장이 인용한 근거로 뒷받침되는지 판정한다(모델은 `LLM_JUDGE_MODEL`).
"""

import re
from collections.abc import Sequence

from pydantic import BaseModel

from flipfact.agent.guardrails import SYMPTOM_WORDS
from flipfact.agent.models import Claim, EvidenceItem
from flipfact.agent.prompts import load_prompt
from flipfact.analyze import Analysis
from flipfact.clients.llm import LLMClient, LLMMessage

VERIFY_PROMPT = "verify_claims_v1"
SAFETY_ASSERTION = re.compile(
    r"안전(하|합|해|한|성)|문제\s?(가\s)?없|금지\s?(성분|물질)[이가은는]?\s?(없|포함되어 있지 않)|"
    r"걱정\s?(할\s)?(필요\s)?없|무해|안심|위험(이|은)?\s?없"
)
# 사용한도를 "사용해도 된다"는 허용으로 바꿔 쓰는 표현. "사용 가능성"은 허용이 아니므로 제외한다.
PERMISSION_WORDING = re.compile(
    r"사용\s*(이\s*)?가능(?!성)|사용\s*(할|하실)\s*수\s*있|사용해도|쓸\s*수\s*있|써도|허용(된|됩|한다|합니다)"
)
# 가능성 근거를 인용한 문장이 반드시 가져야 하는 표현("해당 가능성이 있어 확인이 필요하다" 등)
HEDGE_WORDING = re.compile(r"확인(이|은)?\s*필요|가능성|확정(하지|할 수|되지)|단정")
# 확정·조건부 근거를 "해당 가능성"으로 약하게 쓰는 표현. 조건부의 "확정할 수 없다"나 "한도 준수는 확인이
# 필요하다" 같은 정당한 문장은 걸지 않도록 좁게 잡는다.
UNDER_ASSERTION = re.compile(r"해당(할)?\s*가능성")
# D9: 일본어(가나)는 근거에 있어도 쓰지 않는다. 한자는 근거 원문에 같은 글자가 있을 때만 쓴다.
KANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
HANJA = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
MEDICAL_WORDS = re.compile(
    r"진단|치료|처방|복용|투약|임신|임산부|수유|아토피|피부염|습진|건선|완화|질환|" + SYMPTOM_WORDS
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


class Issue(BaseModel):
    code: str  # D1~D10 또는 L1·L2
    claim_index: int | None  # 문장 단위 문제면 그 번호, 전체 문제(D3)면 None
    message: str
    evidence_id: str | None = None  # D3에서 누락된 근거 id


def under_asserted(text: str, cited: Sequence[EvidenceItem]) -> bool:
    """확정·조건부 규정 근거만 인용한 문장이 "해당 가능성"이라고 썼는가."""
    regulation = [e for e in cited if e.source_type == "regulation"]
    if not regulation or any(e.confidence == "possible" for e in regulation):
        return False
    return bool(UNDER_ASSERTION.search(text))


def deterministic_checks(
    claims: Sequence[Claim], evidence: Sequence[EvidenceItem], analysis: Analysis
) -> list[Issue]:
    by_id = {e.id: e for e in evidence}
    issues: list[Issue] = []
    cited: set[str] = set()
    forbidden = _unchecked_names(analysis)
    for i, claim in enumerate(claims):
        ids = claim.source_ids
        if not ids:
            issues.append(Issue(code="D1", claim_index=i, message="source_id가 없다"))
        unknown = [x for x in ids if x not in by_id]
        if unknown:
            issues.append(
                Issue(
                    code="D2", claim_index=i, message=f"근거 목록에 없는 id: {', '.join(unknown)}"
                )
            )
        cited.update(x for x in ids if x in by_id)
        if claim.origin == "fixed":
            continue  # 코드가 만든 고정 문장은 D4~D7 대상이 아니다
        issues += _text_issues(i, claim, [by_id[x] for x in ids if x in by_id], forbidden)
    for item in evidence:
        if item.source_type == "regulation" and item.id not in cited:
            issues.append(
                Issue(
                    code="D3",
                    claim_index=None,
                    message=f"규정 근거 {item.id}({item.ingredient})가 어떤 문장에서도 언급되지 않았다",
                    evidence_id=item.id,
                )
            )
    return issues


def _text_issues(
    index: int, claim: Claim, cited: Sequence[EvidenceItem], forbidden: Sequence[str]
) -> list[Issue]:
    issues: list[Issue] = []
    hit = next((n for n in forbidden if n in claim.text), None)
    if hit:
        issues.append(
            Issue(
                code="D4",
                claim_index=index,
                message=f"검사하지 못한 토큰/후보 '{hit}'를 규정 판단처럼 언급했다 (후보는 참고, 판정 아님)",
            )
        )
    if SAFETY_ASSERTION.search(claim.text):
        issues.append(Issue(code="D5", claim_index=index, message="안전 단정 문구를 썼다"))
    if PERMISSION_WORDING.search(claim.text):
        issues.append(
            Issue(
                code="D5",
                claim_index=index,
                message="사용한도를 허용처럼 썼다. '사용한도는 ○로 정해져 있다'처럼 중립적으로 쓴다",
            )
        )
    possible = [e.id for e in cited if e.confidence == "possible"]
    if possible and not HEDGE_WORDING.search(claim.text):
        issues.append(
            Issue(
                code="D8",
                claim_index=index,
                message=(
                    f"해당 가능성(확인 필요)인 근거 {', '.join(possible)}를 인용했는데 "
                    "'해당 가능성이 있어 확인이 필요하다'는 표현이 없다"
                ),
            )
        )
    if under_asserted(claim.text, cited):
        issues.append(
            Issue(
                code="D10",
                claim_index=index,
                message=(
                    "확정·조건부 근거인데 '해당 가능성'이라고 약하게 썼다. 확정은 '해당한다'고 쓰고, "
                    "조건부는 '조건은 전성분표로 판단할 수 없다'고만 쓴다"
                ),
            )
        )
    numbers = set(_NUMBER.findall(claim.text))
    allowed = set(_NUMBER.findall(" ".join(e.text for e in cited)))
    extra = sorted(numbers - allowed)
    if extra:
        issues.append(
            Issue(
                code="D6", claim_index=index, message=f"인용한 근거에 없는 숫자: {', '.join(extra)}"
            )
        )
    mixed = _mixed_language(claim.text, cited)
    if mixed:
        issues.append(
            Issue(
                code="D9",
                claim_index=index,
                message=f"한국어 문장에 다른 언어 글자가 섞였다: {', '.join(mixed)}",
            )
        )
    if MEDICAL_WORDS.search(claim.text):
        issues.append(Issue(code="D7", claim_index=index, message="의료 관련 문구를 썼다"))
    return issues


def _mixed_language(text: str, cited: Sequence[EvidenceItem]) -> list[str]:
    """가나 전부와, 인용한 근거 원문에 없는 한자를 찾는다(중복 없이 나온 순서대로)."""
    evidence_text = " ".join(e.text for e in cited)
    found = [c for c in text if KANA.match(c)]
    found += [c for c in text if HANJA.match(c) and c not in evidence_text]
    return list(dict.fromkeys(found))


def _unchecked_names(analysis: Analysis) -> list[str]:
    """검사하지 못한 토큰의 이름과 후보 이름. 다른 토큰의 정식 이름과 같은 것은 뺀다(오탐 방지)."""
    others = {t.text for t in analysis.tokens if t.check.status != "unchecked"}
    names: list[str] = []
    for item in analysis.unchecked():
        names += [item.text, *item.check.candidates]
    return [n for n in dict.fromkeys(names) if n and n not in others]


class Verdict(BaseModel):
    index: int
    supported: bool
    reason: str


class JudgeOutput(BaseModel):
    verdicts: list[Verdict]


def llm_check(
    judge: LLMClient,
    claims: Sequence[Claim],
    indices: Sequence[int],
    evidence: Sequence[EvidenceItem],
) -> list[Issue]:
    """결정적 검사를 통과한 문장(`indices`)만 근거로 뒷받침되는지 LLM에게 묻는다."""
    return llm_check_with_verdicts(judge, claims, indices, evidence)[0]


def llm_check_with_verdicts(
    judge: LLMClient,
    claims: Sequence[Claim],
    indices: Sequence[int],
    evidence: Sequence[EvidenceItem],
) -> tuple[list[Issue], dict[int, Verdict]]:
    """`llm_check`와 같지만 문제 목록과 함께 judge의 판정 전부(통과한 문장 포함)를 돌려준다.

    judge-사람 일치도와 판정 일관성을 재려면 "맞다"고 한 판정도 필요하다. 판정이 빠진 문장은 딕셔너리에 없다.
    """
    if not indices:
        return [], {}
    by_id = {e.id: e for e in evidence}
    lines = []
    for i in indices:
        cited = "\n".join(f"  [{x}] {by_id[x].text}" for x in claims[i].source_ids)
        lines.append(f"문장 {i}: {claims[i].text}\n인용한 근거:\n{cited}")
    result = judge.complete_structured(
        [
            LLMMessage(role="system", content=load_prompt(VERIFY_PROMPT)),
            LLMMessage(role="user", content="\n\n".join(lines)),
        ],
        JudgeOutput,
    )
    verdicts = {v.index: v for v in result.verdicts}
    issues = []
    for i in indices:
        verdict = verdicts.get(i)
        if verdict is None:  # 판정이 빠진 문장은 통과시키지 않는다
            issues.append(
                Issue(code="L1", claim_index=i, message="LLM 검사가 이 문장을 판정하지 않았다")
            )
        elif not verdict.supported:
            issues.append(
                Issue(
                    code="L1", claim_index=i, message=f"근거가 뒷받침하지 않는다: {verdict.reason}"
                )
            )
    return issues, {i: verdicts[i] for i in indices if i in verdicts}
