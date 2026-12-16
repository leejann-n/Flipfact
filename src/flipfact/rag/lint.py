"""지식 문서 점검 보고서. 보고 전용이라 문제가 있어도 예외를 던지지 않는다. (ADR-013)

로더(`load_knowledge`)가 거부하는 문제 전부에 더해, 거부까진 아니지만 사람이 봐야 할 것을 알린다:
같은 문장 중복, 성분 수 상한 초과, 비어 있는 섹션 현황.
"""

from collections import Counter
from collections.abc import Sequence

from flipfact.config import KNOWLEDGE_MAX_INGREDIENTS, KNOWLEDGE_SECTIONS
from flipfact.rag.knowledge import KnowledgeDoc, Problem


def lint_report(docs: Sequence[KnowledgeDoc], problems: Sequence[Problem]) -> list[str]:
    lines = [f"성분 문서 {len(docs)}개, claim {sum(len(d.claims) for d in docs)}개"]
    if len(docs) > KNOWLEDGE_MAX_INGREDIENTS:
        lines.append(f"[경고] 성분이 상한 {KNOWLEDGE_MAX_INGREDIENTS}개를 넘었다")
    for section, label in KNOWLEDGE_SECTIONS.items():
        filled = sum(1 for d in docs if d.section_claims(section))
        lines.append(f"  섹션 {section}({label}): {filled}/{len(docs)}개 성분에 있음")
    duplicates = Counter(c.claim.text for d in docs for c in d.claims)
    for text, count in duplicates.items():
        if count > 1:
            lines.append(f"[경고] 같은 문장이 {count}번 나온다: {text[:40]}")
    lines.append(f"로더가 거부할 문제 {len(problems)}건")
    lines += [f"  - {problem}" for problem in problems]
    return lines
