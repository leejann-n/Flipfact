"""알레르기 평가셋을 만들 때 쓰는 마스터 조회 (ADR-044).

**정규화 모듈(`normalize/`)과 코드를 공유하지 않는다.** 정답 라벨을 매처의 키 규칙으로 만들면
정답이 매처와 같은 쪽으로 쏠린다. 그래서 키 만들기·이름 모으기를 여기서 따로 구현한다.
"""

import random
import re
import sqlite3
import unicodedata
from collections import defaultdict
from pathlib import Path

from flipfact.config import DB_PATH

_DROP = re.compile(r"[^0-9a-z가-힣]")
_INCI_SPLIT = re.compile(r",(?!\d)|(?<!\d),")  # 1,2-헥산다이올의 숫자 쉼표는 나누지 않는다


def allergy_key(text: str) -> str:
    """NFKC, 소문자, 글자·숫자만 남긴다. 대소문자·띄어쓰기·기호 차이를 무시한 비교용 키."""
    return _DROP.sub("", unicodedata.normalize("NFKC", text).lower())


def split_ids(ids: list[str], *, seed: int, test_fraction: float) -> tuple[list[str], list[str]]:
    """성분 id를 시드 고정 셔플로 (dev, test)로 나눈다. 같은 id는 한쪽에만 간다."""
    ordered = sorted(set(ids))
    random.Random(seed).shuffle(ordered)
    n_test = round(test_fraction * len(ordered))
    return sorted(ordered[n_test:]), sorted(ordered[:n_test])


class AllergyMaster:
    """성분 레코드별 이름 문자열·CAS와, 키로 레코드를 찾는 표."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        conn = sqlite3.connect(db_path)
        self._strings: dict[str, list[str]] = {}
        self._by_key: dict[str, set[str]] = defaultdict(set)
        self._literal: set[str] = set()
        self._cas: dict[str, set[str]] = defaultdict(set)
        for ingredient_id, name_ko, name_inci in conn.execute(
            "select id, name_ko, name_inci from ingredients"
        ):
            names = [name_ko] if name_ko else []
            names += [p.strip() for p in _INCI_SPLIT.split(name_inci or "") if p.strip()]
            self._strings[ingredient_id] = names
        for ingredient_id, alias in conn.execute(
            "select ingredient_id, alias from ingredient_aliases"
        ):
            if alias and alias.strip():
                self._strings.setdefault(ingredient_id, []).append(alias.strip())
        for ingredient_id, cas_no in conn.execute(
            "select ingredient_id, cas_no from ingredient_cas"
        ):
            if cas_no:
                self._cas[ingredient_id].add(cas_no.strip())
        conn.close()
        for ingredient_id, names in self._strings.items():
            for name in names:
                self._literal.add(name)
                key = allergy_key(name)
                if key:
                    self._by_key[key].add(ingredient_id)

    def __contains__(self, ingredient_id: str) -> bool:
        return ingredient_id in self._strings

    def all_ids(self) -> list[str]:
        return sorted(self._strings)

    def strings(self, ingredient_id: str) -> list[str]:
        """레코드의 이름 문자열(한글명, INCI 이름들, 이명). 중복은 한 번만."""
        return list(dict.fromkeys(self._strings.get(ingredient_id, [])))

    def name_ko(self, ingredient_id: str) -> str:
        names = self._strings.get(ingredient_id, [])
        return names[0] if names else ""

    def cas(self, ingredient_id: str) -> set[str]:
        return set(self._cas.get(ingredient_id, set()))

    def is_master_string(self, text: str) -> bool:
        """마스터의 이름 문자열과 글자 그대로(정규화 전) 같은가."""
        return text in self._literal

    def ids_for_key(self, key: str) -> set[str]:
        return set(self._by_key.get(key, set()))

    def same_ingredient(self, a: str, b: str) -> bool:
        """같은 `ingredient_id`이거나 CAS가 하나라도 같으면 같은 성분이다 (ADR-044 결정 4)."""
        return a == b or bool(self._cas.get(a, set()) & self._cas.get(b, set()))

    def ambiguous_with(self, ingredient_id: str) -> set[str]:
        """같은 이름 키를 쓰지만 같은 성분으로 이어지지 않는 다른 레코드. 사람이 봐야 한다."""
        others: set[str] = set()
        for name in self._strings.get(ingredient_id, []):
            for other in self._by_key.get(allergy_key(name), set()):
                if other != ingredient_id and not self.same_ingredient(ingredient_id, other):
                    others.add(other)
        return others
