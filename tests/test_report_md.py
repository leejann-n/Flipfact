# ruff: noqa: E501  (한국어 설명 줄 길이)
"""README용 표와 그래프. 게이트 기준선과 실행 로그만 읽는다."""

import csv
import json
from pathlib import Path

from flipfact.eval.report_md import MANUAL_MARKER, history, main, markdown, table_rows

BASELINE = {
    "recorded": {"rules": {"commit": "abc1234", "split": "test"}},
    "suites": {
        "rules": {
            "metrics": {"strict_recall": 0.8888888888888888},
            "counts": {"strict_recall": "16/18"},
        },
        "retrieval": {"metrics": {"mrr": 0.9625}, "counts": {"mrr": "40문항"}},
    },
}


def write_log(path: Path) -> None:
    header = ["time", "commit", "dirty", "kind", "suite", "status", "metrics"]
    rows = [
        ["t1", "aaa", "False", "gate_run", "rules", "pass", json.dumps({"strict_recall": 0.9})],
        ["t2", "bbb", "True", "gate_run", "rules", "fail", json.dumps({"strict_recall": 0.1})],
        ["t3", "ccc", "False", "gate_run", "rules", "skip", "{}"],
        [
            "t4",
            "ddd",
            "False",
            "gate_baseline",
            "rules",
            "recorded",
            json.dumps({"strict_recall": 0.89}),
        ],
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerows([header, *rows])


def test_intervals_are_given_only_for_proportions_with_counts() -> None:
    rows = {(r.suite, r.metric): r for r in table_rows(BASELINE)}

    strict = rows[("rules", "strict_recall")]
    assert strict.interval is not None
    assert round(strict.interval[0], 3) == 0.672 and round(strict.interval[1], 3) == 0.969
    assert rows[("retrieval", "mrr")].interval is None


def test_markdown_always_states_the_split() -> None:
    text = markdown(table_rows(BASELINE))

    assert "| rules | test | strict_recall | 88.9% | 16/18 | 67.2%~96.9% |" in text
    assert "| retrieval | test | mrr | 0.963 |" in text


def test_history_keeps_only_clean_runs_that_have_values(tmp_path: Path) -> None:
    write_log(tmp_path / "log.csv")

    series = history(tmp_path / "log.csv", "rules", "strict_recall")

    assert [(c, v) for c, v in series] == [("aaa", 0.9), ("ddd", 0.89)]


def test_main_writes_the_table_and_both_images(tmp_path: Path) -> None:
    (tmp_path / "b.json").write_text(json.dumps(BASELINE), encoding="utf-8")
    write_log(tmp_path / "log.csv")

    main(
        [
            "--baseline",
            str(tmp_path / "b.json"),
            "--log",
            str(tmp_path / "log.csv"),
            "--out",
            str(tmp_path / "out"),
        ]
    )

    assert "test" in (tmp_path / "out" / "05_eval_summary.md").read_text(encoding="utf-8")
    for name in ("05_eval_intervals.png", "05_eval_history.png"):
        assert (tmp_path / "out" / name).stat().st_size > 1000


def test_regenerating_the_summary_keeps_the_hand_written_section(tmp_path: Path) -> None:
    """judge 신뢰도처럼 baseline에 없는 결과는 표시 줄 아래에 손으로 적는다. 다시 만들 때 지우지 않는다."""
    (tmp_path / "b.json").write_text(json.dumps(BASELINE), encoding="utf-8")
    write_log(tmp_path / "log.csv")
    summary = tmp_path / "05_eval_summary.md"
    manual = f"{MANUAL_MARKER}\n\n## judge 신뢰도\n\n참고용\n"
    summary.write_text("# 지난 표\n\n" + manual, encoding="utf-8")
    args = ["--baseline", str(tmp_path / "b.json"), "--log", str(tmp_path / "log.csv")]

    main([*args, "--out", str(tmp_path)])
    main([*args, "--out", str(tmp_path)])

    text = summary.read_text(encoding="utf-8")
    assert text.endswith(manual) and text.count(MANUAL_MARKER) == 1
    assert "지난 표" not in text
