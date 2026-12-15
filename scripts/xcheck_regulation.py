"""별표 <-> 규제정보 API 양방향 교차 대조를 돌려 결과와 원인 분류용 표본을 만든다. (U8)

사용: uv run python scripts/xcheck_regulation.py
쓰는 파일 (data/eval/regulation_xcheck/):
- xcheck_summary.json : 방향별 단계별 일치 수, 금지·제한 방향 일치 수 등 (항상 새로 쓴다)
- residual_sample.csv : 어긋난 항목 중 시드 고정 표본. 원인 열은 비어 있다.
  이미 있으면 적어 둔 원인이 지워지지 않도록 멈춘다. (`--force`로만 덮어쓴다.)
"""

import argparse
import csv
import json
import sys
from difflib import SequenceMatcher

from flipfact.config import (
    DB_PATH,
    REGULATION_XCHECK_DIR,
    REGULATION_XCHECK_SAMPLE_SIZE,
    REGULATION_XCHECK_SEED,
)
from flipfact.eval.regulation_xcheck import (
    ApiRecord,
    RuleRecord,
    classification_agreement,
    containment_candidates,
    cross_check,
    draw_residual_sample,
    load_inputs,
)
from flipfact.regulation.name_match import variant_key

SAMPLE_PATH = REGULATION_XCHECK_DIR / "residual_sample.csv"
COLUMNS = [
    "방향",
    "id",
    "이름",
    "영문명 / 구분",
    "상대 출처 후보(유사도)",
    "상대 출처 포함 후보",
    "원인",
    "판정자",
    "메모",
]
TOP_CANDIDATES = 3


def candidates(name: str, pool: list[tuple[str, str]]) -> str:
    """상대 출처에서 이름이 가장 비슷한 후보. 원인을 사람이(또는 LLM이) 판단할 때 참고한다."""
    key = variant_key(name)
    scored = sorted(
        ((SequenceMatcher(None, key, variant_key(other)).ratio(), other) for _, other in pool),
        reverse=True,
    )
    return " || ".join(f"{other[:60]} ({score:.2f})" for score, other in scored[:TOP_CANDIDATES])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="기존 표본 파일을 덮어쓴다")
    args = parser.parse_args()
    if SAMPLE_PATH.exists() and not args.force:
        print(f"{SAMPLE_PATH}가 이미 있다. 적어 둔 원인을 지우지 않도록 멈춘다.", file=sys.stderr)
        return 1

    rules, apis = load_inputs(DB_PATH)
    result = cross_check(rules, apis)
    korea = [a for a in apis if a.korea]
    summary = {
        "별표 항목 수": len(rules),
        "API 항목 수": len(apis),
        "API 한국 금지·제한 항목 수": len(korea),
        "별표 -> API (API 전체)": result.rule_to_api.counts(),
        "별표 -> API (한국 표시 항목)": result.rule_to_api_korea.counts(),
        "API(한국) -> 별표": result.api_korea_to_rule.counts(),
        "금지·제한 방향 일치 (별표 -> API 일치 항목)": classification_agreement(
            rules, apis, result
        ),
    }
    REGULATION_XCHECK_DIR.mkdir(parents=True, exist_ok=True)
    (REGULATION_XCHECK_DIR / "xcheck_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    rule_by_id: dict[str, RuleRecord] = {r.id: r for r in rules}
    api_by_id: dict[str, ApiRecord] = {a.id: a for a in apis}
    api_pool = [(a.id, a.name_ko) for a in korea]
    rule_pool = [(r.id, r.names[0]) for r in rules]
    all_rule_names = [(r.id, n) for r in rules for n in r.names]
    api_ids = draw_residual_sample(
        result.api_korea_to_rule.unmatched_ids(),
        REGULATION_XCHECK_SAMPLE_SIZE,
        REGULATION_XCHECK_SEED,
        "api-to-rule",
    )
    rule_ids = draw_residual_sample(
        result.rule_to_api_korea.unmatched_ids(),
        REGULATION_XCHECK_SAMPLE_SIZE,
        REGULATION_XCHECK_SEED,
        "rule-to-api",
    )
    rows = [
        {
            "방향": "API(한국)->별표",
            "id": i,
            "이름": api_by_id[i].name_ko,
            "영문명 / 구분": " / ".join(api_by_id[i].names_en)
            + ("  [금지]" if api_by_id[i].korea_prohibited else "")
            + ("  [제한]" if api_by_id[i].korea_limited else ""),
            "상대 출처 후보(유사도)": candidates(api_by_id[i].name_ko, rule_pool),
            "상대 출처 포함 후보": " || ".join(
                containment_candidates(api_by_id[i].name_ko, all_rule_names)
            ),
        }
        for i in api_ids
    ] + [
        {
            "방향": "별표->API(한국)",
            "id": i,
            "이름": " | ".join(rule_by_id[i].names[:2]),
            "영문명 / 구분": f"별표 {rule_by_id[i].annex} {rule_by_id[i].category}",
            "상대 출처 후보(유사도)": candidates(rule_by_id[i].names[0], api_pool),
            "상대 출처 포함 후보": " || ".join(
                containment_candidates(rule_by_id[i].names[0], api_pool)
            ),
        }
        for i in rule_ids
    ]
    with SAMPLE_PATH.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({"원인": "", "판정자": "", "메모": "", **row})
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"{SAMPLE_PATH}: {len(rows)}행 (시드 {REGULATION_XCHECK_SEED})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
