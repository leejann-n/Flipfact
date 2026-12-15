"""원본 매니페스트 갱신·검증.

사용:
  uv run python scripts/raw_manifest.py update  # data/raw를 훑어 raw_manifest.csv를 다시 만든다
  uv run python scripts/raw_manifest.py verify  # 파일과 매니페스트를 비교한다 (다르면 종료 코드 1)

`update`는 새 원본을 받았을 때만 의도적으로 실행한다. 원본이 조용히 바뀐 것을 `update`로
덮어쓰면 검증의 의미가 없어진다. 바뀐 이유를 확인한 뒤에 실행한다.
"""

import sys

from flipfact.config import MANIFEST_PATH, RAW_DATA_DIR
from flipfact.ingest.manifest import (
    build_manifest,
    read_manifest,
    verify_manifest,
    write_manifest,
)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("update", "verify"):
        print(__doc__)
        return 2
    if argv[1] == "update":
        rows = build_manifest(RAW_DATA_DIR)
        write_manifest(rows, MANIFEST_PATH)
        print(f"{MANIFEST_PATH}: {len(rows)}개 파일 기록")
        return 0
    report = verify_manifest(RAW_DATA_DIR, read_manifest(MANIFEST_PATH))
    for label, paths in (
        ("없음", report.missing),
        ("해시 다름", report.changed),
        ("목록에 없음(경고)", report.unlisted),
    ):
        for path in paths:
            print(f"[{label}] {path}")
    print("검증 통과" if report.ok else "검증 실패: 원본이 매니페스트와 다르다")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
