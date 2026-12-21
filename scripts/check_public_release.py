"""저장소를 공개하기 전 점검: 전체 이력의 비밀 값, 브랜드 원문, 커밋 작성자 노출.

    uv run python scripts/check_public_release.py

종료 코드: 0 = 문제 없음, 1 = 발견됨, 2 = 점검 자체를 못 함(통과로 보면 안 된다).
이 스크립트는 저장소를 고치거나 공개 설정을 바꾸지 않는다. 읽기만 한다.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from flipfact.release.public_check import (
    PublicCheckError,
    commit_identity_domains,
    scan_brand_text,
    scan_secrets,
)

DEFAULT_RAW = Path("data/raw/products/ingredients_raw.txt")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument(
        "--brand-raw", type=Path, default=DEFAULT_RAW, help="브랜드 원문(로컬 전용)"
    )
    args = parser.parse_args()
    found = False
    try:
        secrets = scan_secrets(args.repo)
        print(f"[비밀 값] 전체 이력 검사: {len(secrets)}건")
        for hit in secrets:
            print(f"  {hit.pattern}: {hit.path} 값={hit.masked}")
        brand = scan_brand_text(args.repo, args.brand_raw, history=True)
        print(f"[브랜드 원문] 전체 이력 블롭 검사: {len(brand)}개 파일")
        for b in brand:
            print(f"  {b.path}: 겹치는 제품 {', '.join(b.product_ids[:5])}")
        identities = commit_identity_domains(args.repo)
        print("[커밋 작성자] 공개하면 이력에 이메일 주소가 보인다 (정보. 도메인별 커밋 수):")
        for domain, count in sorted(identities.items()):
            print(f"  {domain}: {count}")
        found = bool(secrets or brand)
    except PublicCheckError as error:
        print(f"점검을 하지 못했다 (통과 아님): {error}", file=sys.stderr)
        return 2
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
