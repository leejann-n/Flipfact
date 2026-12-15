"""매처가 쓰는 성분 마스터 사전. SQLite 마스터에서 읽어 정규화 키로 색인한다.

한 키에 성분이 여럿일 수 있다(예: INCI `Water`는 정제수와 탄산수). 그래서 키마다
근거 종류(표준명 name > 별칭 alias > 영문 INCI inci)별로 성분 id 집합을 따로 둔다.
"""

import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from flipfact.config import DB_PATH
from flipfact.normalize.keys import normalize_key

VIA_PRIORITY = ("name", "alias", "inci")  # 앞쪽 근거가 더 믿을 만하다
_INCI_SPLIT = re.compile(r",(?!\d)")  # 숫자 쉼표(1,2-헥산다이올)는 나누지 않는다


def split_inci(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in _INCI_SPLIT.split(value) if part.strip()]


class MasterTable:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        conn = sqlite3.connect(db_path)
        self.names: dict[str, str] = {}
        self.inci: dict[str, list[str]] = {}
        self.by_key: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        self.key_text: dict[str, str] = {}  # 키 → 처음 본 원래 문자열(임베딩 색인용)
        for ingredient_id, name_ko, name_inci in conn.execute(
            "select id, name_ko, name_inci from ingredients"
        ):
            self.names[ingredient_id] = name_ko
            self.inci[ingredient_id] = split_inci(name_inci)
            self._add(name_ko, ingredient_id, "name")
            for inci in self.inci[ingredient_id]:
                self._add(inci, ingredient_id, "inci")
        for ingredient_id, alias in conn.execute(
            "select ingredient_id, alias from ingredient_aliases"
        ):
            self._add(alias, ingredient_id, "alias")
        conn.close()

    def _add(self, text: str, ingredient_id: str, via: str) -> None:
        key = normalize_key(text)
        if key:
            self.by_key[key][via].add(ingredient_id)
            self.key_text.setdefault(key, text)

    def lookup(self, key: str) -> tuple[str, tuple[str, ...]] | None:
        """키에 해당하는 가장 믿을 만한 근거 종류와, 그 근거로 일치한 성분 id들(정렬)."""
        found = self.by_key.get(key)
        if not found:
            return None
        for via in VIA_PRIORITY:
            if found.get(via):
                return via, tuple(sorted(found[via]))
        return None
