"""사람 검수용 claim 표본을 뽑고, 한 건을 보여 주거나 결과를 기록한다. (K5)

  uv run python scripts/sample_knowledge_claims.py make           # 시트 만들기(이미 있으면 거부)
  uv run python scripts/sample_knowledge_claims.py show N         # N번째 표본 보기
  uv run python scripts/sample_knowledge_claims.py record N ok|error|unsure [메모]
기록은 사람이 답한 것만 한다.
"""

import sys

from flipfact.config import KNOWLEDGE_DIR, KNOWLEDGE_REVIEW_PATH
from flipfact.rag.knowledge import load_knowledge
from flipfact.rag.review_sample import record_result, sample_claims, write_review_sheet


def main(argv: list[str]) -> int:
    docs = load_knowledge(KNOWLEDGE_DIR)
    sample = sample_claims(docs)
    command = argv[1] if len(argv) > 1 else ""
    if command == "make":
        if KNOWLEDGE_REVIEW_PATH.exists():
            print(f"{KNOWLEDGE_REVIEW_PATH}가 이미 있다. 검수 기록을 덮어쓰지 않는다.")
            return 1
        write_review_sheet(KNOWLEDGE_REVIEW_PATH, sample)
        print(f"{len(sample)}건 표본 시트를 만들었다")
        return 0
    if command in ("show", "record") and len(argv) > 2:
        item = sample[int(argv[2]) - 1]
        if command == "record":
            record_result(KNOWLEDGE_REVIEW_PATH, item.claim_id, argv[3], " ".join(argv[4:]))
            print(f"기록: {item.claim_id} -> {argv[3]}")
            return 0
        claim = item.claim
        print(f"[{argv[2]}/{len(sample)}] {item.claim_id} ({item.section})")
        print(f"문장: {claim.text}")
        print(
            f"출처: {claim.source_title}\nURL: {claim.source_url}\n위치: {claim.evidence_locator}"
        )
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
