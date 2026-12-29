"""라우터 평가 사례의 테스트. 문장 내용은 출력하지 않고 개수와 구조만 본다."""

from collections import Counter
from pathlib import Path

from rapidfuzz import fuzz

from flipfact import config
from flipfact.eval.router_cases import load_cases
from flipfact.router.intents import INTENTS

ROOT = Path(__file__).resolve().parents[1]


def keys(path: Path) -> set[str]:
    return {"".join(c.text.split()) for c in load_cases(ROOT / path)}


def test_blank_lines_are_skipped(tmp_path: Path) -> None:
    row = '{"text": "가", "intent": "qa", "source": "ai"}'
    (tmp_path / "c.jsonl").write_text(f"{row}\n\n", encoding="utf-8")
    assert [c.intent for c in load_cases(tmp_path / "c.jsonl")] == ["qa"]


def test_committed_sets_are_balanced_distinct_and_ai_written() -> None:
    for path, per_intent in ((config.ROUTER_DEV_PATH, 15), (config.ROUTER_TEST_PATH, 10)):
        cases = load_cases(ROOT / path)
        assert Counter(c.intent for c in cases) == dict.fromkeys(INTENTS, per_intent)
        assert len(keys(path)) == len(cases)
        assert {c.source for c in cases} == {"ai"}


def test_no_test_sentence_is_also_a_dev_sentence() -> None:
    assert len(keys(config.ROUTER_TEST_PATH) - keys(config.ROUTER_DEV_PATH)) == 60


def test_no_test_sentence_is_close_to_a_dev_sentence() -> None:
    """글자와 숫자만 남긴 뒤의 유사도. 실패해도 문장이 아니라 줄 번호만 보인다."""

    def plain(path: Path) -> list[str]:
        return [
            "".join(ch for ch in c.text.lower() if ch.isalnum()) for c in load_cases(ROOT / path)
        ]

    dev = plain(config.ROUTER_DEV_PATH)
    close = [
        number
        for number, text in enumerate(plain(config.ROUTER_TEST_PATH), start=1)
        if max(fuzz.ratio(text, other) for other in dev) >= config.ROUTER_NEAR_DUPLICATE_RATIO
    ]
    assert close == []
