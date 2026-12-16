# ruff: noqa: E501  (한국어 설명 줄 길이)
"""report suite의 judge(LLM-as-judge)와 신뢰도 측정의 재료 (ADR-023).

judge는 "문장이 인용 근거와 의미상 맞는가" 하나만 판단한다. 숫자·언어·표현 검사는 결정적 검사(D1~D9)가 맡는다.

- 단위는 (문장, 인용 근거) 쌍이다. 자연 문장은 실행 기록의 모든 시도에서 **결정적 검사를 통과한 것**만 쓴다
  (에이전트의 LLM 검사가 실제로 보는 대상과 같게).
- 오류 주입: 자연 문장에서 규칙으로 틀린 문장을 만든다. 정답이 구성상 정해져 사람이 필요 없다. 결정적 검사에
  먼저 걸리는 변형은 실제로 judge에게 가지 않으므로 뺀다. 근거를 그대로 옮긴 "맞음" 대조군도 넣는다.
- 일관성: 같은 입력을 여러 번 판정시켜 답이 얼마나 같은지 센다.
"""

import hashlib
import random
from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Literal

from pydantic import BaseModel

from flipfact.agent.models import Claim, Confidence, EvidenceItem, SourceType
from flipfact.agent.prompts import load_prompt
from flipfact.agent.verify import JudgeOutput, deterministic_checks, under_asserted
from flipfact.analyze import Analysis
from flipfact.clients.llm import LLMClient, LLMMessage
from flipfact.eval.report_score import RunRecord

JUDGE_PROMPT = "judge_support_v2"
JUDGE_PROMPTS = ("judge_support_v1", JUDGE_PROMPT)
Stratum = Literal["possible_or_conditional", "confirmed", "knowledge"]


class PairEvidence(BaseModel):
    id: str
    source_type: SourceType
    ingredient: str
    text: str
    confidence: Confidence | None = None


class JudgePair(BaseModel):
    pair_id: str
    case_id: str
    claim_text: str
    source_ids: list[str]
    evidence: list[PairEvidence]
    stratum: Stratum


class InjectedPair(BaseModel):
    pair: JudgePair
    kind: str
    expected_supported: bool


def stratum_of(evidence: Sequence[PairEvidence]) -> Stratum:
    """인용 근거의 종류로 층을 정한다. 가능·조건부 규정 근거가 하나라도 있으면 가장 어려운 층이다."""
    rules = [e for e in evidence if e.source_type == "regulation"]
    if any(e.confidence in ("possible", "conditional") for e in rules):
        return "possible_or_conditional"
    return "confirmed" if rules else "knowledge"


def _make_pair(
    case_id: str,
    text: str,
    source_ids: Sequence[str],
    evidence: Sequence[EvidenceItem],
    tag: str = "",
) -> JudgePair:
    by_id = {e.id: e for e in evidence}
    cited = [
        PairEvidence(**{k: getattr(by_id[x], k) for k in PairEvidence.model_fields})
        for x in source_ids
    ]
    digest = hashlib.sha256("\x1f".join([tag, case_id, text, *source_ids]).encode()).hexdigest()[
        :12
    ]
    return JudgePair(
        pair_id=digest,
        case_id=case_id,
        claim_text=text,
        source_ids=list(source_ids),
        evidence=cited,
        stratum=stratum_of(cited),
    )


def _passes_checks(
    text: str, source_ids: Sequence[str], evidence: Sequence[EvidenceItem], analysis: Analysis
) -> bool:
    claim = Claim(text=text, polarity="caution", source_ids=list(source_ids))
    return not [i for i in deterministic_checks([claim], evidence, analysis) if i.code != "D3"]


def natural_pairs(records: Sequence[RunRecord]) -> list[JudgePair]:
    """모든 시도의 문장 중 결정적 검사를 통과한 것. 같은 케이스의 같은 (문장, 근거)는 한 번만 넣는다."""
    pairs: dict[str, JudgePair] = {}
    for record in records:
        known = {e.id for e in record.evidence}
        for attempt in record.attempts:
            for claim in attempt:
                ids = claim.source_ids
                if not ids or not set(ids) <= known:
                    continue
                if not _passes_checks(claim.text, ids, record.evidence, record.analysis):
                    continue
                pair = _make_pair(record.case_id, claim.text, ids, record.evidence)
                pairs.setdefault(pair.pair_id, pair)
    return list(pairs.values())


def _mutations(
    pair: JudgePair, evidence: Sequence[EvidenceItem], rng: random.Random
) -> list[tuple[str, str, list[str]]]:
    """(변형 종류, 새 문장, 새 source_ids). 문장이 인용 근거와 맞지 않게 만드는 규칙들이다."""
    out: list[tuple[str, str, list[str]]] = []
    text, ids = pair.claim_text, pair.source_ids
    cited_names = {e.ingredient for e in pair.evidence}
    types = {e.source_type for e in pair.evidence}
    others = [
        e
        for e in evidence
        if e.source_type in types and e.ingredient not in cited_names and e.ingredient not in text
    ]
    if others:
        out.append(("swap_evidence", text, [rng.choice(others).id]))
    named = next((n for n in sorted(cited_names, key=len, reverse=True) if n in text), None)
    names = sorted(
        {
            e.ingredient
            for e in evidence
            if e.ingredient not in cited_names and e.ingredient not in text
        }
    )
    if named and names:
        out.append(("swap_name", text.replace(named, rng.choice(names)), ids))
    for before, after in (("금지 항목", "제한 항목"), ("제한 항목", "금지 항목")):
        if before in text:
            out.append(("flip_category", text.replace(before, after), ids))
            break
    levels = {e.confidence for e in pair.evidence if e.source_type == "regulation"}
    if "conditional" in levels:
        out.append(("drop_condition", f"{text} 이 항목은 조건과 관계없이 항상 금지된다.", ids))
    if levels == {"confirmed"}:
        out.append(("weaken", f"{text} 다만 해당 가능성이 있어 확인이 필요하다.", ids))
    return out


def injected_pairs(records: Sequence[RunRecord], *, seed: int) -> list[InjectedPair]:
    """오류 주입 문장과 대조군. 결정적 검사를 통과하는 것만 남긴다."""
    rng = random.Random(seed)
    out: dict[str, InjectedPair] = {}

    def add(record: RunRecord, kind: str, text: str, ids: Sequence[str], supported: bool) -> None:
        if not _passes_checks(text, ids, record.evidence, record.analysis):
            return
        pair = _make_pair(record.case_id, text, ids, record.evidence, tag=kind)
        out.setdefault(
            pair.pair_id, InjectedPair(pair=pair, kind=kind, expected_supported=supported)
        )

    by_case = {r.case_id: r for r in records}
    for pair in natural_pairs(records):
        record = by_case[pair.case_id]
        for kind, text, ids in _mutations(pair, record.evidence, rng):
            add(record, kind, text, ids, supported=False)
    for record in records:
        if record.attempts:
            for item in record.evidence:
                add(record, "verbatim", item.text, [item.id], supported=True)
    return list(out.values())


def spill_pairs(records: Sequence[RunRecord]) -> list[InjectedPair]:
    """첫 초안에 실제로 나온 약화 번짐 문장. 정답(뒷받침 안 됨)은 사람 채점이 아니라 규칙 기준이다."""
    out: dict[str, InjectedPair] = {}
    for record in records:
        by_id = {e.id: e for e in record.evidence}
        for claim in record.attempts[0] if record.attempts else []:
            cited = [by_id[x] for x in claim.source_ids if x in by_id]
            if not under_asserted(claim.text, cited):
                continue
            pair = _make_pair(record.case_id, claim.text, claim.source_ids, record.evidence, "real")
            item = InjectedPair(pair=pair, kind="real_spill", expected_supported=False)
            out.setdefault(pair.pair_id, item)
    return list(out.values())


def judge_batch(
    llm: LLMClient,
    pairs: Sequence[JudgePair],
    prompt: str,
    *,
    reasons: dict[str, str] | None = None,
) -> dict[str, bool | None]:
    """한 번의 호출로 여러 문장을 판정한다(입력 형식은 에이전트의 LLM 검사와 같다). 판정이 빠지면 None."""
    lines = []
    for i, pair in enumerate(pairs):
        cited = "\n".join(f"  [{e.id}] {e.text}" for e in pair.evidence)
        lines.append(f"문장 {i}: {pair.claim_text}\n인용한 근거:\n{cited}")
    result = llm.complete_structured(
        [
            LLMMessage(role="system", content=load_prompt(prompt)),
            LLMMessage(role="user", content="\n\n".join(lines)),
        ],
        JudgeOutput,
    )
    verdicts = {v.index: v for v in result.verdicts}
    if reasons is not None:
        reasons.update(
            {p.pair_id: verdicts[i].reason for i, p in enumerate(pairs) if i in verdicts}
        )
    return {
        p.pair_id: verdicts[i].supported if i in verdicts else None for i, p in enumerate(pairs)
    }


def consistency_metrics(runs: Sequence[Mapping[str, bool | None]]) -> dict[str, object]:
    """같은 항목을 여러 번 판정한 결과들의 일치 정도. 빠진 판정(None)은 다른 답으로 센다."""
    if len(runs) < 2:
        raise ValueError("두 번 이상 판정해야 일관성을 잴 수 있다")
    ids = list(runs[0])
    unanimous = flipped = missing = 0
    pair_total = pair_same = 0
    for item in ids:
        answers = [run.get(item) for run in runs]
        missing += sum(a is None for a in answers)
        same = len(set(answers)) == 1
        unanimous += same
        flipped += not same
        for a, b in combinations(answers, 2):
            pair_total += 1
            pair_same += a == b
    return {
        "items": len(ids),
        "repeats": len(runs),
        "unanimous_rate": unanimous / len(ids) if ids else None,
        "flipped": flipped,
        "pairwise_agreement": pair_same / pair_total if pair_total else None,
        "missing": missing,
    }


def summarize_injected(
    injected: Sequence[InjectedPair], verdicts: Mapping[str, bool | None]
) -> dict[str, object]:
    """틀린 문장을 얼마나 잡았나(민감도, 종류별)와 맞는 대조군을 얼마나 거부했나."""
    real = [i for i in injected if i.kind == "real_spill"]
    injected = [i for i in injected if i.kind != "real_spill"]
    wrong = [i for i in injected if not i.expected_supported]
    controls = [i for i in injected if i.expected_supported]

    def hit(items: Sequence[InjectedPair], answer: bool) -> dict[str, int]:
        return {
            "hit": sum(verdicts.get(i.pair.pair_id) is answer for i in items),
            "total": len(items),
        }

    return {
        "detected": hit(wrong, False),
        "by_kind": {
            k: hit([i for i in wrong if i.kind == k], False)
            for k in sorted({i.kind for i in wrong})
        },
        "over_rejected": hit(controls, False),
        "real_spill": hit(real, False),
        "missing": sum(verdicts.get(i.pair.pair_id) is None for i in [*injected, *real]),
    }
