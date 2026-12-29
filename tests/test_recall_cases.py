"""회수 매칭 평가 사례 생성(ADR-049)의 테스트. 업체·제품 이름은 가상이다."""

from flipfact.eval.recall_cases import RecallScore, build_cases, score_cases, select_threshold
from flipfact.ingest.recalls import RecallRecord
from flipfact.recall.matcher import name_key


def record(item: str, company: str) -> RecallRecord:
    return RecallRecord(
        source_id=f"RC-{item}",
        company=company,
        item_name=item,
        reason="r",
        command_date="20261101",
        open_end_date="20291231",
        make_no="",
        note="",
    )


RECORDS = [
    record(f"가상{i} {kind}", f"업체{i}") for i in range(10) for kind in ("샴푸", "브라운 크림")
]
PRODUCTS = [f"다른 제품 {i} 세럼" for i in range(20)]


def test_companies_do_not_cross_the_split() -> None:
    cases = build_cases(RECORDS, PRODUCTS, seed=1)
    by_split = {
        split: {c.company for c in cases if c.split == split and c.expected}
        for split in ("dev", "test")
    }
    assert by_split["dev"] and by_split["test"]
    assert not by_split["dev"] & by_split["test"]


def test_the_same_seed_gives_the_same_cases() -> None:
    assert build_cases(RECORDS, PRODUCTS, seed=1) == build_cases(RECORDS, PRODUCTS, seed=1)


def test_negatives_never_equal_a_recalled_name() -> None:
    recalled = {name_key(r.item_name) for r in RECORDS}
    negatives = [c for c in build_cases(RECORDS, PRODUCTS, seed=1) if not c.expected]
    assert {c.kind for c in negatives} == {"product", "sibling"}
    assert not {name_key(c.query) for c in negatives} & recalled


def test_positive_variants_differ_from_the_name_and_point_back_to_it() -> None:
    cases = [c for c in build_cases(RECORDS, PRODUCTS, seed=1) if c.expected]
    assert {c.kind for c in cases} == {"exact", "spacing", "typo", "volume", "company"}
    typos = [c for c in cases if c.kind == "typo"]
    assert all(name_key(c.query) != name_key(c.expected) for c in typos)


def test_score_counts_misses_and_false_alarms_separately() -> None:
    cases = build_cases(RECORDS, PRODUCTS, seed=1)
    score = score_cases(cases, RECORDS, threshold=101)  # 아무것도 못 찾는 임계값
    assert score.misses == score.positives
    assert score.false_alarms == 0


def test_threshold_keeps_false_alarms_within_target_then_minimises_misses() -> None:
    scores = {
        70.0: RecallScore(positives=100, misses=1, negatives=100, false_alarms=30),
        85.0: RecallScore(positives=100, misses=8, negatives=100, false_alarms=5),
        90.0: RecallScore(positives=100, misses=8, negatives=100, false_alarms=2),
        95.0: RecallScore(positives=100, misses=20, negatives=100, false_alarms=0),
    }
    assert select_threshold(scores) == 90.0  # 동률(85·90)이면 높은 값


def test_threshold_falls_back_to_fewest_false_alarms() -> None:
    scores = {
        80.0: RecallScore(positives=10, misses=0, negatives=10, false_alarms=5),
        90.0: RecallScore(positives=10, misses=3, negatives=10, false_alarms=2),
    }
    assert select_threshold(scores) == 90.0
