"""라우터 평가 사례 로더의 테스트."""

from collections import Counter
from pathlib import Path

import pytest

from flipfact import config
from flipfact.eval.router_cases import load_dev, load_test_form, write_test_form
from flipfact.router.intents import INTENTS

ROOT = Path(__file__).resolve().parents[1]


def test_blank_form_has_the_same_number_of_rows_for_every_intent(tmp_path: Path) -> None:
    write_test_form(tmp_path / "form.csv", per_intent=10)
    lines = (tmp_path / "form.csv").read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 1 + 10 * len(INTENTS)
    assert load_test_form(tmp_path / "form.csv") == []


def fill(path: Path, texts: list[str], encoding: str = "utf-8-sig") -> None:
    write_test_form(path, per_intent=2)
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    for i, text in enumerate(texts, start=1):
        lines[i] += text
    path.write_text("\n".join(lines) + "\n", encoding=encoding)


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp949"])
def test_filled_rows_are_human_cases_with_the_rows_label(tmp_path: Path, encoding: str) -> None:
    fill(tmp_path / "form.csv", ["첫 문장", '"쉼표, 있는 문장"'], encoding)
    cases = load_test_form(tmp_path / "form.csv")
    assert [(c.text, c.intent, c.source) for c in cases] == [
        ("첫 문장", "analyze", "human"),
        ("쉼표, 있는 문장", "analyze", "human"),
    ]


def test_the_same_sentence_twice_is_rejected(tmp_path: Path) -> None:
    fill(tmp_path / "form.csv", ["같은 문장", "같은  문장"])
    with pytest.raises(ValueError, match="중복"):
        load_test_form(tmp_path / "form.csv")


def test_committed_dev_set_has_fifteen_distinct_sentences_per_intent() -> None:
    cases = load_dev(ROOT / config.ROUTER_DEV_PATH)
    assert Counter(c.intent for c in cases) == dict.fromkeys(INTENTS, 15)
    assert len({"".join(c.text.split()) for c in cases}) == 90
    assert {c.source for c in cases} == {"ai"}
