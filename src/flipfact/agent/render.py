# ruff: noqa: E501  (한국어 설명 줄 길이)
"""리포트를 사람이 읽는 텍스트로 만든다. 결정적이며 LLM을 쓰지 않는다. (UI도 같은 자료를 쓴다)

결정적 섹션(규정 판정, "검사하지 못함(후보: 참고, 판정 아님)", "공식 근거 없음")은 Phase 03의 형식을
그대로 쓰고, 그 아래에 근거 각주가 달린 설명 문장과 근거 목록을 붙인다.
"""

from flipfact.agent.models import AnalysisReport
from flipfact.analyze import format_analysis


def render_report(report: AnalysisReport) -> str:
    lines = [format_analysis(report.analysis)]
    if report.claims:
        lines += ["", "■ 설명 (각주는 아래 근거 목록의 id)"]
        for claim in report.claims:
            marks = "".join(f"[{i}]" for i in claim.source_ids)
            tag = "" if claim.origin == "llm" else "(고정 문장) "
            lines.append(f"- {tag}{claim.text} {marks}")
    if report.evidence:
        lines += ["", "■ 근거 목록"]
        for e in report.evidence:
            kind = "규정" if e.source_type == "regulation" else "지식"
            lines.append(f"[{e.id}] {kind} · {e.ingredient} · 출처: {e.source_ref}")
            if e.url:
                lines.append(f"      {e.url}")
    if report.uncertainty_notes:
        lines += ["", "■ 확인 필요·한계"]
        lines += [f"- {n}" for n in report.uncertainty_notes]
    if report.medical_notice:
        lines += ["", "■ 안내", report.medical_notice]
    if report.profile_notes:
        lines += ["", "■ 내가 표시한 정보"]
        lines += [f"- {n}" for n in report.profile_notes]
    lines += ["", report.disclaimer]
    return "\n".join(lines)
