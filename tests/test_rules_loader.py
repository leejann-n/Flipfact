"""루틴 규칙·통념 파일 로더: 한 항목이라도 어기면 파일 전체를 거부한다 (ADR-045)."""

import copy
from pathlib import Path

import pytest
import yaml

from flipfact.personalize.rules_loader import (
    RuleLoadError,
    load_myths,
    load_rules,
    unreviewed_lines,
)

SOURCE = {
    "source_url": "https://www.law.go.kr/x",
    "source_title": "고시",
    "accessed": "2026-12-23",
    "evidence_locator": "별표 1",
}
RULE = {
    "id": "aha",
    "strength": "caution",
    "trigger": {"groups": ["aha"]},
    "summary": "자외선 차단제를 함께 쓰라는 문구가 있습니다.",
    **SOURCE,
}
GOOD = {
    "groups": [
        {"id": "aha", "members": [{"name": "글라이콜릭애씨드", "source_url": "https://x.gov/a"}]}
    ],
    "rules": [RULE, RULE | {"id": "soap", "trigger": {"product_types": ["soap"]}}],
}
MYTH = {
    "id": "morning",
    "groups": ["aha"],
    "claim": "아침에 써야 한다",
    "checked_on": "2026-12-23",
    "searched": [{"title": "고시 별표 1", "how": "원문 확인"}],
}


def write(tmp_path: Path, data: object, name: str = "r.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def test_valid_file_loads(tmp_path: Path) -> None:
    rules = load_rules(write(tmp_path, GOOD))
    assert [r.id for r in rules.rules] == ["aha", "soap"]
    assert rules.members("aha") == ["글라이콜릭애씨드"]


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["rules"][1].update(summary="설명 [확인필요]"),
        lambda d: d["rules"][1].update(summary="설명 [ 확인 필요 ]"),
        lambda d: d["rules"][1].pop("source_url"),
        lambda d: d["rules"][1].update(source_url="law.go.kr"),
        lambda d: d["rules"][1].update(severity="high"),
        lambda d: d["rules"][1].update(strength="danger"),
        lambda d: d["rules"][1].update(trigger={"groups": ["nope"]}),
        lambda d: d["rules"][1].update(trigger={}),
        lambda d: d["rules"][1].update(id="aha"),
        lambda d: d["groups"][0]["members"][0].pop("source_url"),
        lambda d: d.update(rules=[]),
    ],
)
def test_one_bad_item_rejects_whole_file(tmp_path: Path, change) -> None:  # type: ignore[no-untyped-def]
    data = copy.deepcopy(GOOD)
    change(data)
    with pytest.raises(RuleLoadError):
        load_rules(write(tmp_path, data))


@pytest.mark.parametrize("text", ["", "rules: [", "- 1"])
def test_unreadable_file_rejected(tmp_path: Path, text: str) -> None:
    path = tmp_path / "r.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(RuleLoadError):
        load_rules(path)


def test_missing_file_rejected(tmp_path: Path) -> None:
    with pytest.raises(RuleLoadError):
        load_rules(tmp_path / "none.yaml")


def test_myth_loads(tmp_path: Path) -> None:
    assert load_myths(write(tmp_path, {"myths": [MYTH]}), {"aha"})[0].id == "morning"


@pytest.mark.parametrize(
    "myth",
    [
        MYTH | {"searched": []},
        MYTH | {"groups": ["nope"]},
        MYTH | {"claim": "[확인필요]"},
        {k: v for k, v in MYTH.items() if k != "checked_on"},
    ],
)
def test_bad_myth_rejected(tmp_path: Path, myth: dict) -> None:
    with pytest.raises(RuleLoadError):
        load_myths(write(tmp_path, {"myths": [MYTH | {"id": "ok"}, myth]}), {"aha"})


def test_unreviewed_lines_reports_position(tmp_path: Path) -> None:
    path = tmp_path / "r.yaml"
    path.write_text("a: 1\nb: 설명 [확인필요]\n", encoding="utf-8")
    assert unreviewed_lines(path) == [(2, "b: 설명 [확인필요]")]
