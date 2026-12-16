"""지식 claim을 출처 레코드와 대조한다. (K4, ADR-013) 문제가 있으면 종료 코드 1.

실행: uv run python scripts/verify_knowledge_sources.py
출처 원본 파일의 해시는 `uv run python scripts/raw_manifest.py verify`로 따로 확인한다.
"""

import sqlite3
import sys

from flipfact.config import DB_PATH, KNOWLEDGE_DIR
from flipfact.rag.knowledge import load_knowledge
from flipfact.rag.verify import verify_docs
from flipfact.regulation.index import load_rules


def main() -> int:
    docs = load_knowledge(KNOWLEDGE_DIR)  # 형식 문제가 있으면 여기서 거부된다
    conn = sqlite3.connect(DB_PATH)
    definitions = dict(conn.execute("select id, origin_definition from ingredients"))
    conn.close()
    problems = verify_docs(docs, {r.id: r for r in load_rules()}, definitions)
    claims = sum(len(d.claims) for d in docs)
    for problem in problems:
        print(f"[불일치] {problem}")
    print(f"claim {claims}개 중 문제 {len(problems)}건")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
