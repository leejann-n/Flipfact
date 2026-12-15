"""합성 스트레스 테스트셋을 만든다 (ADR-008). 같은 마스터 DB와 시드면 항상 같은 결과가 나온다."""

from collections import Counter

from flipfact.config import STRESS_DIR
from flipfact.eval.normalize_stress import cases_path, generate, write_cases


def main() -> None:
    for split in ("dev", "test"):
        cases = generate(split)
        write_cases(cases_path(STRESS_DIR, split), cases)
        print(split, len(cases), dict(Counter(c.perturbation for c in cases)))


if __name__ == "__main__":
    main()
