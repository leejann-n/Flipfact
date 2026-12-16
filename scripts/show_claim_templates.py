"""claim을 만드는 틀 전체와, 틀마다 실제 claim 예시 1개를 보여 준다. (ADR-013)

실행: uv run python scripts/show_claim_templates.py
"""

from flipfact.config import KNOWLEDGE_DIR
from flipfact.rag.knowledge import load_knowledge
from flipfact.rag.templates import TEMPLATES, extract


def main() -> None:
    docs = load_knowledge(KNOWLEDGE_DIR)
    examples: dict[str, tuple[str, str, str]] = {}
    counts: dict[str, int] = {}
    for doc in docs:
        for item in doc.claims:
            found = extract(item.claim.text)
            if found:
                counts[found[0].id] = counts.get(found[0].id, 0) + 1
                examples.setdefault(
                    found[0].id, (item.claim_id, item.claim.text, item.claim.evidence_locator)
                )
    for number, template in enumerate(TEMPLATES, start=1):
        count = counts.get(template.id, 0)
        print(f"[틀 {number}] {template.id} (섹션 {template.section}, claim {count}개)")
        print(f"  틀:   {template.text}")
        for slot, source in template.slots.items():
            print(f"  슬롯 {{{slot}}} <- {source}")
        example = examples.get(template.id)
        if example:
            print(f"  예시: {example[1]}\n        ({example[0]}, 위치 {example[2]})")
        else:
            print("  예시: (현재 claim 없음)")
        print()


if __name__ == "__main__":
    main()
