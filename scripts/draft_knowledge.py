"""지식 문서 초안을 공식 자료(API 응답·고시 별표)에서 만든다. (K3, ADR-013)

실행: uv run python scripts/draft_knowledge.py
입력: data/manual/knowledge_ingredients.csv, 로컬 DB. 출력: data/raw/knowledge/<성분id>.yaml
같은 입력이면 같은 파일이 나온다. 결과는 반드시 `lint_knowledge.py`, K4 검증, K5 표본 검수를 거친다.
"""

import csv
import sqlite3
from datetime import date
from pathlib import Path

import yaml

from flipfact.config import DB_PATH, KNOWLEDGE_DIR, KNOWLEDGE_SELECTION_PATH
from flipfact.rag.draft import draft_document
from flipfact.regulation.index import load_rules

MANIFEST_PATH = Path("data/manifests/raw_manifest.csv")


def snapshot_date(prefix: str) -> date:
    with MANIFEST_PATH.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["path"].startswith(prefix):
                text = row["snapshot_date"]
                return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    raise SystemExit(f"{MANIFEST_PATH}에 {prefix} 항목이 없다")


def main() -> None:
    rules = {r.id: r for r in load_rules()}
    conn = sqlite3.connect(DB_PATH)
    definitions = dict(conn.execute("select id, origin_definition from ingredients"))
    conn.close()
    api_date = snapshot_date("data_go_kr/")
    rule_date = snapshot_date("regulation/")
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    with KNOWLEDGE_SELECTION_PATH.open(encoding="utf-8", newline="") as handle:
        selected = list(csv.DictReader(handle))
    for row in selected:
        rule_ids = [r for r in row["annex_rule_ids"].split(";") if r]
        doc = draft_document(
            row["ingredient_id"],
            row["name_ko"],
            definitions.get(row["ingredient_id"]),
            [rules[r] for r in rule_ids],
            api_date,
            rule_date,
        )
        text = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=100)
        (KNOWLEDGE_DIR / f"{row['ingredient_id']}.yaml").write_text(
            text, encoding="utf-8", newline="\n"
        )
    print(f"{len(selected)}개 성분의 초안을 {KNOWLEDGE_DIR}에 썼다")


if __name__ == "__main__":
    main()
