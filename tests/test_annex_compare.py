"""이중 대조 비교기와 Wilson 구간 테스트."""

import pytest

from flipfact.eval.annex_compare import compare_annex, normalize, summarize
from flipfact.eval.metrics import wilson_interval
from flipfact.ingest.annex_parser import AnnexEntry
from flipfact.ingest.annex_pdf import PdfEntry


def h(seq: int, name: str, **kw: object) -> AnnexEntry:
    base: dict[str, object] = {
        "id": f"a2-보존제-{seq:04d}",
        "source_id": "x",
        "annex": 2,
        "category": "보존제",
        "seq": seq,
        "name_raw": name,
        "name": name,
        "limit_raw": None,
        "note_raw": None,
        "cas_raw": [],
        "chemical_names": [],
    }
    return AnnexEntry(**{**base, **kw})  # type: ignore[arg-type]


def p(seq: int, name: str, **kw: object) -> PdfEntry:
    return PdfEntry(**{"annex": 2, "seq": seq, "page": 1, "name": name, **kw})  # type: ignore[arg-type]


def test_normalize_removes_all_whitespace_and_applies_nfkc() -> None:
    assert normalize(" 글 루\n타랄 ＡＢ ") == "글루타랄AB"
    assert normalize(None) == ""


def test_identical_entries_match() -> None:
    pairs = compare_annex(
        [h(1, "글루타랄", limit_raw="0.1%", cas_raw=["111-30-8"])],
        [p(1, "글루타랄", limit="0.1%", cas=["111-30-8"])],
        2,
    )

    assert [x.status for x in pairs] == ["match"]
    assert pairs[0].hwpx_id == "a2-보존제-0001"


def test_whitespace_and_line_break_differences_are_ignored() -> None:
    pairs = compare_annex(
        [h(1, "글루타랄(펜탄-1,5-디알)", note_raw="에어로졸(스프레이에 한함)\n제품에는 사용금지")],
        [
            p(
                1,
                "글 루 타 랄 ( 펜 탄\n-1,5-디알)",
                note="에어로졸(스프레\n이에 한함)\n제품에는\n사용금지",
            )
        ],
        2,
    )

    assert pairs[0].status == "match"


def test_cas_separators_are_not_content() -> None:
    pairs = compare_annex(
        [h(1, "납", cas_raw=["7439-92-1", "301-04-2/", "15347-57-6"])],
        [p(1, "납", cas=["7439-92-1", "301-04-2/\n15347-57-6"])],
        2,
    )

    assert pairs[0].status == "match"


def test_cas_value_difference_is_reported_per_field() -> None:
    pairs = compare_annex(
        [h(1, "가", cas_raw=["133-15-6"], limit_raw="1%")],
        [p(1, "가", cas=["133-15-63"], limit="1%")],
        2,
    )

    assert pairs[0].status == "field_diff"
    assert [d.field for d in pairs[0].diffs] == ["cas"]
    assert (pairs[0].diffs[0].hwpx, pairs[0].diffs[0].pdf) == ("133-15-6", "133-15-63")


def test_original_footnote_marks_must_agree_on_both_sides() -> None:
    pairs = compare_annex([h(1, "아닐린1)")], [p(1, "아닐린1)")], 2)

    assert pairs[0].status == "match"


def test_name_typo_with_same_count_is_a_field_diff_not_two_orphans() -> None:
    pairs = compare_annex(
        [h(1, "가나다"), h(2, "라마바"), h(3, "사아자")],
        [p(1, "가나다"), p(2, "라마사"), p(3, "사아자")],
        2,
    )

    assert [x.status for x in pairs] == ["match", "field_diff", "match"]
    assert pairs[1].diffs[0].field == "name"


def test_split_or_missing_entries_become_one_sided_pairs() -> None:
    pairs = compare_annex(
        [h(1, "가나다"), h(2, "라마바"), h(3, "사아자")],
        [p(1, "가나다"), p(2, "사아자")],
        2,
    )

    assert [x.status for x in pairs] == ["match", "hwpx_only", "match"]
    assert pairs[1].hwpx_id == "a2-보존제-0002"


def test_unequal_changed_block_is_not_paired_by_guessing() -> None:
    pairs = compare_annex(
        [h(1, "앞"), h(2, "하나"), h(3, "둘"), h(4, "뒤")],
        [p(1, "앞"), p(2, "다른하나"), p(3, "뒤")],
        2,
    )

    assert [x.status for x in pairs].count("hwpx_only") == 2
    assert [x.status for x in pairs].count("pdf_only") == 1


def test_none_and_empty_string_are_equal() -> None:
    pairs = compare_annex([h(1, "가", limit_raw=None)], [p(1, "가", limit="")], 2)

    assert pairs[0].status == "match"


def test_summary_counts_and_rates() -> None:
    pairs = compare_annex(
        [h(1, "가", limit_raw="1%"), h(2, "나"), h(3, "다")],
        [p(1, "가", limit="2%"), p(2, "나"), p(3, "다"), p(4, "라")],
        2,
    )

    summary = summarize(pairs, hwpx_total=3, pdf_total=4)

    assert (summary.matched, summary.field_diff, summary.hwpx_only, summary.pdf_only) == (
        2,
        1,
        0,
        1,
    )
    assert summary.match_rate == pytest.approx(2 / 3)
    assert summary.needs_review == 2
    assert summary.field_mismatch_counts["limit"] == 1
    assert summary.field_mismatch_counts["name"] == 0


# ---- 쪽 경계에서 잘린 항목 ----------------------------------------------------------------


def split_pair(**second: object) -> tuple[list[AnnexEntry], list[PdfEntry]]:
    """HWPX 한 항목이 PDF에서 쪽 경계에 걸려 둘로 나뉜 모양 (실제: 히드록시벤조모르포 + 린)."""
    hwpx = [
        h(1, "앞"),
        h(
            2,
            "히드록시벤조모르포린",
            cas_raw=["26021-57-8"],
            chemical_names=["히드록시벤조모르폴린"],
        ),
        h(3, "뒤"),
    ]
    first = p(2, "히드록시벤조모르포", page=19, cas=["26021-57-8"], chem=["히드록시벤조모르"])
    defaults: dict[str, object] = {
        "page": 20,
        "starts_at_page_top": True,
        "chem": ["폴린"],
    }
    pdf = [p(1, "앞"), first, p(3, "린", **{**defaults, **second}), p(4, "뒤")]
    return hwpx, pdf


def test_page_boundary_split_is_merged_when_concatenation_equals() -> None:
    hwpx, pdf = split_pair()

    pairs = compare_annex(hwpx, pdf, 2)

    assert [x.status for x in pairs] == ["match", "match", "match"]
    merged = pairs[1]
    assert merged.boundary_merged is True
    assert merged.hwpx_id == "a2-보존제-0002"
    assert merged.pdf_seqs == [2, 3]
    assert pairs[0].boundary_merged is False


def test_boundary_merge_can_be_turned_off_for_before_numbers() -> None:
    hwpx, pdf = split_pair()

    pairs = compare_annex(hwpx, pdf, 2, merge_page_splits=False)

    assert sorted(x.status for x in pairs) == [
        "hwpx_only",
        "match",
        "match",
        "pdf_only",
        "pdf_only",
    ]


def test_no_merge_when_second_part_is_not_at_page_top() -> None:
    hwpx, pdf = split_pair(starts_at_page_top=False)

    pairs = compare_annex(hwpx, pdf, 2)

    assert [x.status for x in pairs].count("hwpx_only") == 1


def test_no_merge_when_pages_are_not_consecutive() -> None:
    hwpx, pdf = split_pair(page=25)

    assert [x.status for x in compare_annex(hwpx, pdf, 2)].count("hwpx_only") == 1


def test_no_merge_when_concatenated_values_differ() -> None:
    """합친 값이 다르면 경계 문제로 덮어 두지 않고 사람이 보게 한다."""
    hwpx, pdf = split_pair(cas=["1-1-1"])

    pairs = compare_annex(hwpx, pdf, 2)

    assert [x.status for x in pairs].count("hwpx_only") == 1
    assert [x.status for x in pairs].count("pdf_only") == 2


def test_summary_counts_boundary_merged_separately() -> None:
    hwpx, pdf = split_pair()

    summary = summarize(compare_annex(hwpx, pdf, 2), hwpx_total=3, pdf_total=4)

    assert summary.matched == 3
    assert summary.boundary_merged == 1
    assert summary.match_rate == 1.0


# ---- Wilson ------------------------------------------------------------------------------


def test_wilson_matches_documented_values() -> None:
    assert wilson_interval(99, 100) == pytest.approx((0.946, 0.998), abs=0.001)
    assert wilson_interval(30, 30)[0] == pytest.approx(0.886, abs=0.001)
    assert wilson_interval(15, 15)[0] == pytest.approx(0.796, abs=0.001)
    assert wilson_interval(100, 100)[0] == pytest.approx(0.963, abs=0.001)


def test_wilson_stays_within_unit_interval_and_rejects_bad_input() -> None:
    low, high = wilson_interval(0, 5)
    assert low == 0.0 and 0 < high < 1
    assert wilson_interval(5, 5)[1] == 1.0
    with pytest.raises(ValueError):
        wilson_interval(1, 0)
    with pytest.raises(ValueError):
        wilson_interval(6, 5)
