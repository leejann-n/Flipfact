"""지식 문서 점검 보고서를 출력한다. (보고 전용: 문제가 있어도 종료 코드는 0이다)

실행: uv run python scripts/lint_knowledge.py
출처 대조(숫자·명칭·원문 복사·해시)는 `verify_knowledge_sources.py`가 한다.
"""

from flipfact.config import DB_PATH, KNOWLEDGE_DIR
from flipfact.rag.knowledge import check_knowledge_dir
from flipfact.rag.lint import lint_report
from flipfact.regulation.index import load_master_names


def main() -> None:
    if not KNOWLEDGE_DIR.exists():
        print(f"{KNOWLEDGE_DIR}가 없다. 지식 문서를 아직 만들지 않았다.")
        return
    known = set(load_master_names(DB_PATH)) if DB_PATH.exists() else None
    docs, problems = check_knowledge_dir(KNOWLEDGE_DIR, known_ingredient_ids=known)
    print("\n".join(lint_report(docs, problems)))


if __name__ == "__main__":
    main()
