"""rules 평가셋 (b): 실제 제품 성분표의 금지·제한 성분 라벨. (ADR-014)

라벨러(사람)가 전부 라벨링하는 대신 **규제정보 API로 후보를 만들고 후보만 사람이 확인**한다.
API는 별표와 독립된 출처이고, 후보 비교는 checker가 쓰지 않는 느슨한 이름 비교(`name_match`)다.
후보에 안 걸린 토큰은 `no_candidate`로 기록한다. 사람이 음성으로 확인한 것이 아니다.
한계: API가 놓친 규제 성분은 평가셋에서도 빠진다.
"""

import csv
import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import BaseModel

from flipfact.config import (
    RULES_PRODUCT_LIST_FILE,
    RULES_PRODUCT_QUOTA,
    RULES_PRODUCT_SEED,
)
from flipfact.eval.normalize_gold import token_sha8
from flipfact.eval.regulation_xcheck import ApiRecord, RuleRecord, build_index, first_match
from flipfact.normalize.parser import IngredientToken


def select_products(
    split_ids: Mapping[str, Sequence[str]],
    language_of: Mapping[str, str],
    *,
    seed: int = RULES_PRODUCT_SEED,
    quota: Mapping[str, Mapping[str, int]] = RULES_PRODUCT_QUOTA,
) -> dict[str, list[str]]:
    """분할마다 언어별로 무작위 선택한다. 성분 내용은 보지 않는다. 같은 입력이면 같은 결과다."""
    chosen: dict[str, list[str]] = {}
    for split, per_language in quota.items():
        by_language: dict[str, list[str]] = defaultdict(list)
        for product_id in sorted(split_ids[split]):
            by_language[language_of[product_id]].append(product_id)
        picked: list[str] = []
        for language, count in sorted(per_language.items()):
            pool = by_language[language]
            if len(pool) < count:
                raise ValueError(f"{split}의 {language} 제품이 {count}개보다 적다: {len(pool)}")
            picked += random.Random(f"{seed}:{split}:{language}").sample(pool, count)
        chosen[split] = sorted(picked)
    return chosen


def write_product_list(base_dir: Path, chosen: Mapping[str, Sequence[str]]) -> None:
    for split, ids in chosen.items():
        path = base_dir / split / RULES_PRODUCT_LIST_FILE
        header = (
            f"# rules 평가셋 (b) 제품 목록 (시드 {RULES_PRODUCT_SEED}, 언어별 무작위, ADR-014). "
            "한 번 정한 뒤 바꾸지 않는다.\n"
        )
        path.write_text(header + "\n".join(ids) + "\n", encoding="utf-8", newline="\n")


def read_product_list(base_dir: Path, split: str) -> list[str]:
    path = base_dir / split / RULES_PRODUCT_LIST_FILE
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]


class Candidate(BaseModel):
    """API가 한국 금지·제한 항목으로 가리키는 토큰. 사람이 맞는지 확인한다."""

    product_id: str
    token_index: int
    token_sha8: str
    token_text: str
    level: str  # name_match의 일치 단계 (EXACT/VARIANT/GROUP/ENGLISH)
    api_ids: list[str]
    api_names: list[str]
    korea_prohibited: bool
    korea_limited: bool
    annex_hints: list[str] = []  # 사람이 별표와 대조하도록 돕는 참고(이름 비교로 찾은 별표 항목)


class CandidateFinder:
    """토큰을 API의 한국 금지·제한 항목과 느슨하게 대조한다. checker의 키·색인을 쓰지 않는다."""

    def __init__(self, apis: Sequence[ApiRecord], rules: Sequence[RuleRecord] = ()) -> None:
        self._korea = {a.id: a for a in apis if a.korea}
        self._index = build_index([(a.id, [a.name_ko], a.names_en) for a in self._korea.values()])
        self._hints = self._annex_hints(rules)

    def _annex_hints(self, rules: Sequence[RuleRecord]) -> dict[str, list[str]]:
        """API 항목마다 이름이 같은 별표 항목을 찾아 사람이 대조할 참고로 둔다. 판정이 아니다."""
        if not rules:
            return {}
        by_id = {r.id: r for r in rules}
        index = build_index([(r.id, r.names, []) for r in rules])
        hints = {}
        for api in self._korea.values():
            link = first_match(api.id, [api.name_ko], api.names_en, index)
            hints[api.id] = [
                f"별표 {by_id[i].annex} {by_id[i].category} {by_id[i].names[0]}".replace("  ", " ")
                for i in link.counterparts
            ]
        return hints

    def find(self, product_id: str, tokens: Sequence[IngredientToken]) -> list[Candidate]:
        found = []
        for token in tokens:
            names = [token.text, *token.alternatives]
            link = first_match(f"{product_id}:{token.index}", names, names, self._index)
            if not link.counterparts:
                continue
            matched = [self._korea[i] for i in link.counterparts]
            found.append(
                Candidate(
                    product_id=product_id,
                    token_index=token.index,
                    token_sha8=token_sha8(token),
                    token_text=token.text,
                    level=link.level,
                    api_ids=[a.id for a in matched],
                    api_names=[a.name_ko for a in matched],
                    korea_prohibited=any(a.korea_prohibited for a in matched),
                    korea_limited=any(a.korea_limited for a in matched),
                    annex_hints=[h for a in matched for h in self._hints.get(a.id, [])],
                )
            )
        return found


SHEET_COLUMNS = [
    "split",
    "product_id",
    "token_index",
    "token_sha8",
    "token_text",
    "level",
    "api_names",
    "api_korea",
    "annex_hint",
    "answer",
    "note",
]


def write_sheet(path: Path, split: str, candidates: Sequence[Candidate]) -> None:
    """확인용 시트(원문 포함, 로컬 전용). `answer`는 사람이 채운다. checker 결과는 넣지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SHEET_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for c in candidates:
            korea = "+".join(
                label
                for label, flag in (("금지", c.korea_prohibited), ("제한", c.korea_limited))
                if flag
            )
            writer.writerow(
                {
                    "split": split,
                    "product_id": c.product_id,
                    "token_index": c.token_index,
                    "token_sha8": c.token_sha8,
                    "token_text": c.token_text,
                    "level": c.level,
                    "api_names": " | ".join(c.api_names),
                    "api_korea": korea,
                    "annex_hint": " | ".join(c.annex_hints),
                    "answer": "",
                    "note": "",
                }
            )
