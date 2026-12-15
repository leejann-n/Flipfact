"""별표 규정 항목을 성분 마스터에 연결하는 비율을 재고 연결 안 된 목록을 쓴다. (U9)

사용: uv run python scripts/measure_rule_master_link.py
쓰는 파일 (data/eval/regulation_link/): link_summary.json, unlinked_rules.csv
"""

import csv
import json

from flipfact.config import DB_PATH, REGULATION_LINK_DIR
from flipfact.eval.regulation_link import UNLINKED, link_rules, load_link_inputs, summarize_links


def main() -> int:
    rules, masters = load_link_inputs(DB_PATH)
    links = link_rules(rules, masters)
    summary = summarize_links(rules, links, masters)
    REGULATION_LINK_DIR.mkdir(parents=True, exist_ok=True)
    (REGULATION_LINK_DIR / "link_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    by_rule = {r.id: r for r in rules}
    with (REGULATION_LINK_DIR / "unlinked_rules.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["항목 id", "별표", "구분", "이름", "CAS"])
        for link in links:
            if link.method == UNLINKED:
                rule = by_rule[link.rule_id]
                writer.writerow(
                    [rule.id, rule.annex, rule.category, rule.names[0], " ; ".join(rule.cas)]
                )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
