"""별표 유의사항의 염류 정의에서 양이온·음이온 단어를 읽는다.

별표 2의 유의사항은 `염류`를 예로 정의한다. 예: `염류의 예 : 소듐, 포타슘, ... 클로라이드, ... 등`,
`염류 : 양이온염으로 소듐, ... 및 에탄올아민, 음이온염으로 클로라이드, ...`.
`X 및 그 염류`로 적힌 규정 항목에 `소듐 X`, `X 설페이트`가 해당하는지 볼 때 이 단어들을 쓴다.
단어는 별표 원문에서 읽은 것이고 직접 고른 목록이 아니다. 정의가 `등`이 붙은 예시라
모든 염을 담지는 못한다.
"""

import json
import re
import sqlite3
from pathlib import Path

from flipfact.config import DB_PATH

_LABEL_WORDS = {"염류", "염류의", "예", "등", "및", "양이온염으로", "음이온염으로"}
_WORD = re.compile(r"[가-힣]{2,}")


def parse_salt_words(definition: str) -> list[str]:
    """`N. 염류의 예 : 소듐, 포타슘 ... 등` 형태의 정의 한 줄에서 단어를 뽑는다."""
    _, _, body = definition.partition(":")
    words = _WORD.findall(body if body else definition)
    return list(dict.fromkeys(w for w in words if w not in _LABEL_WORDS))


def load_salt_words(db_path: Path = DB_PATH) -> list[str]:
    """DB의 별표 유의사항 중 `염류` 정의에서 단어를 모은다. 정렬해서 항상 같은 순서다."""
    conn = sqlite3.connect(db_path)
    try:
        found: set[str] = set()
        for (definitions,) in conn.execute("select definitions from annex_tables"):
            definition = json.loads(definitions).get("염류")
            if definition:
                found.update(parse_salt_words(definition))
        return sorted(found)
    finally:
        conn.close()
