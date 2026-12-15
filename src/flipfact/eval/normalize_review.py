# ruff: noqa: E501  (한국어 설명 줄 길이)
"""test 라벨을 사람이 대화로 확인하는 도구.

- 확인 큐(순서, 무작위 추출)는 한 번 만들고 고정한다. 순서: tier C → tier A 중 글자가 다른 묶음 → tier B → tier A 무작위.
- **사람의 답만 기록한다.** 답이 없는 묶음은 어떤 값으로도 채우지 않는다.
- 답 형식은 `o` 또는 `x 정답`. 정답은 마스터 ID, 표준명, 또는 parse_error / not_in_master / not_an_ingredient.
- `apply_answers`는 확인한 묶음에만 `checked=human`을 붙이고, `x`는 사람이 준 정답으로 라벨을 바꾼다.
- 큐·답 파일에는 브랜드 원문이 들어 있으므로 `data/eval/local/`(gitignore)에만 둔다.
"""

import csv
import json
import random
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from flipfact.config import DB_PATH, NORMALIZE_REVIEW_RANDOM_A, NORMALIZE_REVIEW_SEED
from flipfact.eval.normalize_candidates import MasterIndex
from flipfact.eval.normalize_gold import (
    CHECKED_RULE,
    CHECKED_RULE_R4,
    CHECKED_RULE_R5,
    INGREDIENT,
    KINDS,
    GoldLabel,
    read_labels,
    write_labels,
)
from flipfact.eval.normalize_rules import NameKeyTable, apply_rules

GroupKey = tuple[str, str, str, str]  # (tier, kind, token, label_name)
STAGES = ("C", "A_diff", "B", "A_random")


def build_queue(
    sheet_rows: list[dict[str, str]],
    labels_ids: dict[tuple[str, int], tuple[str, ...]],
    index: MasterIndex,
    db_path: Path = DB_PATH,
) -> list[dict[str, Any]]:
    """`sheet_rows`: normalize_review_test.csv의 행. 묶음마다 확인 정보를 붙여 큐로 만든다."""
    groups: dict[GroupKey, list[dict[str, str]]] = defaultdict(list)
    for row in sheet_rows:
        groups[(row["tier"], row["kind"], row["token"], row["label_name"])].append(row)
    conn = sqlite3.connect(db_path)

    def inci(ingredient_id: str) -> str:
        found = conn.execute(
            "select name_inci from ingredients where id = ?", (ingredient_id,)
        ).fetchone()
        return (found[0] if found else "") or ""

    items: dict[GroupKey, dict[str, Any]] = {}
    for key, rows in groups.items():
        tier, kind, token, label_name = key
        first = rows[0]
        ids = labels_ids[(first["product_id"], int(first["token_index"]))]
        proposal = index.propose([token])
        items[key] = {
            "tier": tier,
            "kind": kind,
            "token": token,
            "label_name": label_name,
            "label_ids": list(ids),
            "label_inci": inci(ids[0]) if ids else "",
            "note": first["note"],
            "rows": [[r["product_id"], int(r["token_index"])] for r in rows],
            "candidates": [
                {
                    "id": c.ingredient_id,
                    "name": c.name_ko,
                    "inci": inci(c.ingredient_id),
                    "via": c.via,
                    "score": c.score,
                }
                for c in proposal.candidates[:3]
            ],
        }
    conn.close()
    ordered = sorted(items, key=lambda k: (items[k]["rows"][0][0], items[k]["rows"][0][1]))
    c_keys = [k for k in ordered if k[0] == "C"]
    a_all = [k for k in ordered if k[0] == "A"]
    a_diff = [k for k in a_all if k[2] != k[3]]
    a_rest = [k for k in a_all if k[2] == k[3]]
    rng = random.Random(NORMALIZE_REVIEW_SEED)
    a_random = rng.sample(a_rest, min(NORMALIZE_REVIEW_RANDOM_A, len(a_rest)))
    b_keys = [k for k in ordered if k[0] == "B"]
    queue: list[dict[str, Any]] = []
    for stage, keys in (("C", c_keys), ("A_diff", a_diff), ("B", b_keys), ("A_random", a_random)):
        for key in keys:
            queue.append({"no": len(queue) + 1, "stage": stage, **items[key]})
    return queue


def save_queue(path: Path, queue: list[dict[str, Any]]) -> None:
    if path.exists():
        raise FileExistsError(f"{path}가 이미 있다. 확인 큐는 한 번만 만든다.")
    path.write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")


def load_queue(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


ANSWER_FIELDS = ["no", "answer", "reply", "memo", "recorded_at"]


def parse_answer(reply: str) -> str:
    """`o` 또는 `x 정답` → 'o' 또는 'x:정답'. 그 밖의 형식은 에러로 거부한다."""
    text = reply.strip()
    if text.lower() == "o":
        return "o"
    if text.lower().startswith("x ") and text[2:].strip():
        return "x:" + text[2:].strip()
    raise ValueError(f"답 형식이 아니다(o 또는 'x 정답'): {reply!r}")


def read_memos(path: Path) -> dict[int, str]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {int(r["no"]): r.get("memo", "") for r in csv.DictReader(f) if r.get("memo")}


def read_answers(path: Path) -> dict[int, str]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {int(r["no"]): r["answer"] for r in csv.DictReader(f)}


def record_answer(
    path: Path,
    no: int,
    reply: str,
    queue_size: int,
    memo: str = "",
    now: datetime | None = None,
) -> None:
    """사람이 준 답 하나를 추가한다. 이미 답한 번호나 큐 밖 번호는 거부한다."""
    if not 1 <= no <= queue_size:
        raise ValueError(f"큐에 없는 번호: {no}")
    if no in read_answers(path):
        raise ValueError(f"{no}번은 이미 답이 기록돼 있다. 고치려면 파일을 직접 수정한다.")
    answer = parse_answer(reply)
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ANSWER_FIELDS, lineterminator="\n")
        if new:
            writer.writeheader()
        writer.writerow(
            {
                "no": no,
                "answer": answer,
                "reply": reply.strip(),
                "memo": memo.strip(),
                "recorded_at": (now or datetime.now()).isoformat(timespec="seconds"),
            }
        )


def resolve_correction(text: str, db_path: Path = DB_PATH) -> tuple[str, tuple[str, ...]]:
    """사람이 준 정답을 (kind, ids)로 바꾼다. 못 찾거나 애매하면 에러."""
    if text in KINDS - {INGREDIENT}:
        return text, ()
    conn = sqlite3.connect(db_path)
    if text.startswith("ing_"):
        rows = conn.execute("select id from ingredients where id = ?", (text,)).fetchall()
    else:
        rows = conn.execute("select id from ingredients where name_ko = ?", (text,)).fetchall()
    conn.close()
    if len(rows) != 1:
        raise ValueError(f"정답 '{text}'에 해당하는 마스터 항목이 {len(rows)}개다")
    return INGREDIENT, (rows[0][0],)


def apply_answers(
    labels: list[GoldLabel],
    queue: list[dict[str, Any]],
    answers: dict[int, str],
    db_path: Path = DB_PATH,
    memos: dict[int, str] | None = None,
) -> list[GoldLabel]:
    """답한 묶음의 행에만 checked='human'을 붙인다. 'x'는 사람이 준 정답으로 라벨을 바꾼다."""
    memos = memos or {}
    by_row: dict[tuple[str, int], tuple[str, tuple[str, ...] | None, str]] = {}
    for item in queue:
        answer = answers.get(item["no"])
        if answer is None:
            continue
        correction = None
        if answer.startswith("x:"):
            correction = resolve_correction(answer[2:], db_path)
        for product_id, token_index in item["rows"]:
            by_row[(product_id, token_index)] = (answer, correction, memos.get(item["no"], ""))  # type: ignore[assignment]
    result = []
    for label in labels:
        hit = by_row.get((label.product_id, label.token_index))
        if hit is None or label.split != "test":
            result.append(label)
            continue
        _answer, correction, memo = hit
        if correction is None:
            result.append(
                label.model_copy(update={"checked": "human", "note": _join_note(label.note, memo)})
            )
        else:
            kind, ids = correction  # type: ignore[misc]
            result.append(
                label.model_copy(
                    update={
                        "kind": kind,
                        "ingredient_ids": ids,
                        "source": "human",
                        "needs_review": False,
                        "checked": "human",
                    }
                )
            )
    return result


def apply_rule_checks(
    labels: list[GoldLabel],
    queue: list[dict[str, Any]],
    answers: dict[int, str],
    table: NameKeyTable,
) -> list[GoldLabel]:
    """사람이 답하지 않은 묶음 중, 규칙이 확정했고 결과가 라벨과 같은 것만 checked를 붙인다.

    R1~R3가 하나라도 맞으면 'rule', R5가 맞으면 'rule_r5', R4만 맞으면 'rule_r4'. 규칙이 라벨과 다르거나 충돌하거나
    기권하면 건드리지 않는다(사람이 본다). 사람이 이미 확인한 행은 덮어쓰지 않는다.
    """
    by_row: dict[tuple[str, int], tuple[str, str]] = {}
    for item in queue:
        if item["no"] in answers:
            continue
        outcome = apply_rules(item["token"], table)
        if outcome.status != "decided" or (outcome.kind, outcome.ingredient_ids) != (
            item["kind"],
            tuple(item["label_ids"]),
        ):
            continue
        rules = sorted({h.rule for h in outcome.hits})
        group = _check_group_of(rules)
        for product_id, token_index in item["rows"]:
            by_row[(product_id, token_index)] = (group, ",".join(rules))
    result = []
    for label in labels:
        hit = by_row.get((label.product_id, label.token_index))
        if hit is None or label.split != "test" or label.checked == "human":
            result.append(label)
        else:
            group, rules = hit
            result.append(
                label.model_copy(
                    update={"checked": group, "note": _join_note_rule(label.note, rules)}
                )
            )
    return result


def _check_group_of(rules: list[str]) -> str:
    """R1~R3가 하나라도 맞으면 rule, 아니면 R5가 맞으면 rule_r5, R4만이면 rule_r4."""
    if any(not r.startswith(("R4", "R5")) for r in rules):
        return CHECKED_RULE
    return CHECKED_RULE_R5 if any(r.startswith("R5") for r in rules) else CHECKED_RULE_R4


def _join_note_rule(note: str, rules: str) -> str:
    return f"{note} [규칙] {rules}" if note else f"[규칙] {rules}"


def _join_note(note: str, memo: str) -> str:
    """사람이 준 메모를 기존 메모 뒤에 붙인다. (사람 메모는 '[사람]'으로 구분)"""
    return f"{note} [사람] {memo}" if note and memo else (f"[사람] {memo}" if memo else note)


def format_table(items: list[dict[str, Any]]) -> str:
    """여러 묶음을 한 표로 보여준다. 원문 토큰, 라벨 표준명, 영문 INCI를 나란히 둔다."""
    lines = ["| 번호 | 원문 토큰 | 라벨 표준명 | 영문 INCI |", "|---|---|---|---|"]
    for item in items:
        name = item["label_name"] if item["kind"] == INGREDIENT else f"({item['kind']})"
        lines.append(f"| {item['no']} | {item['token']} | {name} | {item['label_inci']} |")
    return "\n".join(lines)


def format_item(item: dict[str, Any]) -> str:
    """한 묶음을 사람이 읽기 좋게 적는다. (대화로 보여줄 때 쓴다)"""
    lines = [
        f"[{item['no']}번 · {item['stage']} · tier {item['tier']} · {len(item['rows'])}행] 원문 토큰: {item['token']}"
    ]
    label = item["label_name"] or "(마스터 항목 없음)"
    lines.append(
        f"  내 라벨: {item['kind']} → {label}"
        + (f" / {item['label_inci']}" if item["label_inci"] else "")
    )
    for i, cand in enumerate(item["candidates"], 1):
        lines.append(f"  후보 {i}: {cand['name']} / {cand['inci']} ({cand['via']} {cand['score']})")
    if item["note"]:
        lines.append(f"  판단 이유: {item['note']}")
    return "\n".join(lines)


__all__ = ["write_labels", "read_labels"]
