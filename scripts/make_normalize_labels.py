# ruff: noqa: E501  (한국어 설명 줄 길이)
"""정규화 정답 라벨 후보를 만든다 (U4).

- 후보는 `eval/normalize_candidates.py`가 만든다. 정규화 매처(`normalize/`)와 코드를 공유하지 않는다.
- 확신이 높은(이름이 마스터 표준명·별칭·INCI와 유일하게 일치) 토큰은 자동으로 라벨한다 (tier A/B).
- 나머지는 `data/eval/local/llm_decisions.csv`(LLM이 후보를 보고 정한 판단, 사람 미확인)로 라벨한다 (tier C).
  판단이 없는 토큰이 하나라도 있으면 에러로 멈춘다.
- 커밋하는 것은 원문 없는 `data/eval/normalize_labels.csv`뿐이다. 원문이 들어간 확인용 시트는
  `data/eval/local/`(gitignore)에 만든다.
"""

import csv
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from flipfact.config import DB_PATH, NORMALIZE_EVAL_DIR, PRODUCTS_RAW_DIR
from flipfact.eval.normalize_candidates import MasterIndex, Proposal
from flipfact.eval.normalize_gold import (
    INGREDIENT,
    TIER_A,
    TIER_B,
    TIER_C,
    GoldLabel,
    read_labels,
    token_sha8,
    write_labels,
)
from flipfact.eval.normalize_split import read_split
from flipfact.ingest.products import load_available_records
from flipfact.normalize.parser import IngredientToken, parse_ingredients

LOCAL = Path(NORMALIZE_EVAL_DIR) / "local"
DECISIONS = LOCAL / "llm_decisions.csv"
LABELS = Path(NORMALIZE_EVAL_DIR) / "normalize_labels.csv"


def load_decisions() -> list[dict[str, str]]:
    with DECISIONS.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def find_decision(text: str, decisions: list[dict[str, str]]) -> dict[str, str] | None:
    for d in decisions:
        pattern = d["pattern"]
        if (
            (d["mode"] == "eq" and text == pattern)
            or (d["mode"] == "in" and pattern in text)
            or (d["mode"] == "re" and re.search(pattern, text))
        ):
            return d
    return None


def master_id_by_name(name: str) -> str:
    import sqlite3

    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("select id from ingredients where name_ko = ?", (name,)).fetchall()
    conn.close()
    if len(rows) != 1:
        raise SystemExit(f"마스터에서 표준명 '{name}'이 {len(rows)}개다. 판단 파일을 고쳐야 한다.")
    return rows[0][0]


def label_token(
    split: str,
    product_id: str,
    token: IngredientToken,
    proposal: Proposal,
    decisions: list[dict[str, str]],
    undecided: list[str],
) -> GoldLabel | None:
    base = {
        "split": split,
        "product_id": product_id,
        "token_index": token.index,
        "token_sha8": token_sha8(token),
    }
    if proposal.confidence == "high":
        top = proposal.candidates[0]
        tier = TIER_A if any(c.via == "exact_name" for c in proposal.candidates) else TIER_B
        return GoldLabel(
            **base,
            kind=INGREDIENT,
            ingredient_ids=(top.ingredient_id,),
            source="auto_exact",
            tier=tier,
            needs_review=False,
        )
    decision = find_decision(token.text, decisions)
    if decision is None:
        undecided.append(f"{product_id}#{token.index}: {token.text}")
        return None
    ids = (master_id_by_name(decision["master_name"]),) if decision["master_name"] else ()
    return GoldLabel(
        **base,
        kind=decision["kind"],
        ingredient_ids=ids,
        source="llm_candidate",
        tier=TIER_C,
        needs_review=True,
        note=decision["note"],
    )


def main() -> None:
    if (
        LABELS.exists()
        and any(lab.checked == "human" for lab in read_labels(LABELS))
        and "--force" not in sys.argv
    ):
        sys.exit(
            "사람이 확인한 라벨이 있어 덮어쓰지 않는다. 정말 다시 만들려면 --force (확인 답은 apply로 다시 반영해야 한다)."
        )
    records = {r.product_id: r for r in load_available_records(PRODUCTS_RAW_DIR)}
    index = MasterIndex()
    decisions = load_decisions()
    labels: list[GoldLabel] = []
    undecided: list[str] = []
    sheet: list[dict[str, str]] = []
    for split in ("dev", "test"):
        for product_id in read_split(Path(NORMALIZE_EVAL_DIR), split):
            for token in parse_ingredients(records[product_id].raw_text):
                proposal = index.propose([token.text, *token.alternatives])
                label = label_token(split, product_id, token, proposal, decisions, undecided)
                if label is None:
                    continue
                labels.append(label)
                sheet.append(
                    {
                        "split": split,
                        "product_id": product_id,
                        "token_index": str(token.index),
                        "token": token.text,
                        "kind": label.kind,
                        "label_name": index.names.get(label.ingredient_ids[0], "")
                        if label.ingredient_ids
                        else "",
                        "tier": label.tier,
                        "needs_review": str(int(label.needs_review)),
                        "candidates": " ; ".join(
                            f"{c.name_ko}({c.via},{c.score})" for c in proposal.candidates[:3]
                        ),
                        "note": label.note,
                        "human_decision": "",
                    }
                )
    if undecided:
        sys.exit("판단이 없는 토큰:\n" + "\n".join(undecided))
    write_labels(LABELS, labels)
    LOCAL.mkdir(parents=True, exist_ok=True)
    for split in ("dev", "test"):
        write_sheets(split, [r for r in sheet if r["split"] == split])
    report(labels)


def write_sheets(split: str, rows: list[dict[str, str]]) -> None:
    fields = list(rows[0])
    with (LOCAL / f"normalize_review_{split}.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    # 묶음 시트: 같은 (토큰 → 라벨)은 한 줄로 합쳐서 한 번에 확인한다
    groups: dict[tuple[str, str, str, str], list[str]] = defaultdict(list)
    for r in rows:
        groups[(r["tier"], r["kind"], r["token"], r["label_name"])].append(
            f"{r['product_id']}#{r['token_index']}"
        )
    with (LOCAL / f"normalize_review_{split}_grouped.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "tier",
                "kind",
                "token",
                "label_name",
                "rows",
                "where(예시)",
                "ok(맞으면 o, 아니면 정답)",
            ]
        )
        for (tier, kind, token, name), where in sorted(groups.items()):
            writer.writerow([tier, kind, token, name, len(where), " ".join(where[:3]), ""])


def report(labels: list[GoldLabel]) -> None:
    for split in ("dev", "test"):
        part = [lab for lab in labels if lab.split == split]
        tiers = Counter(lab.tier for lab in part)
        kinds = Counter(lab.kind for lab in part)
        print(
            f"{split}: 제품 {len({lab.product_id for lab in part})}, 토큰 {len(part)}, "
            f"tier {dict(sorted(tiers.items()))}, kind {dict(sorted(kinds.items()))}, "
            f"needs_review {sum(lab.needs_review for lab in part)}"
        )


if __name__ == "__main__":
    main()
