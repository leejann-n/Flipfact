"""rules 평가셋 (a) 별표 항목 80건을 뽑아 data/eval/dev|test/에 쓴다. (ADR-014)

시드는 `config.RULES_EVAL_SEED`이고 추출 전에 정해 커밋했다. 같은 DB면 같은 결과가 나온다.
실행: uv run python scripts/make_rules_annex_cases.py
"""

from flipfact.eval.rules_cases import sample_annex_cases, write_annex_cases
from flipfact.regulation.index import load_rules


def main() -> None:
    cases = sample_annex_cases(load_rules())
    write_annex_cases(cases)
    for split in ("dev", "test"):
        picked = [c for c in cases if c.split == split]
        by_annex = {a: sum(1 for c in picked if c.annex == a) for a in (1, 2)}
        print(f"{split}: {len(picked)}건 (별표 1: {by_annex[1]}, 별표 2: {by_annex[2]})")


if __name__ == "__main__":
    main()
