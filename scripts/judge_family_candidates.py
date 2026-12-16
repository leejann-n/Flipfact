"""계열 후보를 결정적 기준(ADR-016)으로 판정한다. `--write`면 승인된 계열을 표에 추가한다.

실행: uv run python scripts/judge_family_candidates.py [--write]
"""

import csv
import sys

from flipfact.config import FAMILIES_PATH
from flipfact.regulation.families import find_series_candidates
from flipfact.regulation.family_criteria import (
    apply_user_decision,
    judge_candidate,
    load_user_decisions,
)
from flipfact.regulation.index import load_rules

HEADER = ["family_alias", "member_rule_id", "source_id", "note"]


def main(write: bool) -> None:
    rules = load_rules()
    by_id = {rule.id: rule for rule in rules}
    decisions = load_user_decisions()
    verdicts = [
        apply_user_decision(judge_candidate(c, rules), decisions)
        for c in find_series_candidates(rules)
    ]
    for v in verdicts:
        print(
            f"[{v.decision}] {v.alias} ({len(v.rule_ids)}개) 어간={v.stem}: {'; '.join(v.reasons)}"
        )
    if not write:
        return
    with FAMILIES_PATH.open(encoding="utf-8", newline="") as handle:
        existing = {(r["family_alias"], r["member_rule_id"]) for r in csv.DictReader(handle)}
    added = 0
    with FAMILIES_PATH.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        for v in verdicts:
            if v.decision != "approved":
                continue
            for rule_id in v.rule_ids:
                if (v.alias, rule_id) in existing:
                    continue
                note = f"ADR-016 기준 승인: {v.reasons[0]} (별표 {by_id[rule_id].annex})"
                writer.writerow([v.alias, rule_id, by_id[rule_id].source_id, note])
                added += 1
    print(f"추가한 행: {added}")


if __name__ == "__main__":
    main("--write" in sys.argv[1:])
