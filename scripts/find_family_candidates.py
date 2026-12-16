"""별표 이름에서 "번호가 붙은 계열" 후보를 찾아 보여준다. (보고 전용, 표를 고치지 않는다)

계열명(예: `rose ketones`)은 사람이 보고 `data/manual/ingredient_families.csv`에 넣는다.
실행: uv run python scripts/find_family_candidates.py
"""

from flipfact.regulation.families import find_series_candidates
from flipfact.regulation.index import load_rules


def main() -> None:
    rules = {rule.id: rule for rule in load_rules()}
    candidates = find_series_candidates(list(rules.values()))
    print(f"계열 후보 {len(candidates)}개 (번호가 붙은 이름이 모인 묶음)")
    for candidate in candidates:
        print(f"\n[{candidate.stem}] {len(candidate.rule_ids)}개")
        for rule_id, name in zip(candidate.rule_ids, candidate.names, strict=True):
            rule = rules[rule_id]
            print(f"  {rule_id}  {name}  | 한도: {(rule.limit_raw or '').splitlines()[:1]}")


if __name__ == "__main__":
    main()
