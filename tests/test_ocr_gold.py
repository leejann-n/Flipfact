"""OCR 정답: 두 초안을 만들고, 불일치만 사람이 고른다 (ADR-028)."""

import pytest
from PIL import Image

from flipfact import config
from flipfact.clients.llm import LLMTruncatedError
from flipfact.clients.vision_llm import FakeVision
from flipfact.eval.ocr_gold import (
    Draft,
    EstimateOffError,
    align,
    build_gold,
    decision_row,
    draft_images,
    ingredient_names,
    locate_line,
    resolve,
    score_against,
    score_names,
    silver_gaps,
    silver_segments,
)

HAIKU = "claude-haiku-5-5"


def test_ingredient_names_uses_the_section_extractor_and_parser() -> None:
    assert ingredient_names("[전성분] 정제수, 글리세린\n[주의사항] 없음") == ["정제수", "글리세린"]


def test_case_and_spacing_differences_are_not_disagreements() -> None:
    segments = align(["Aqua", "Cocos Nucifera Oil"], ["AQUA", "Cocos  nucifera oil"])

    assert [s.options for s in segments] == [None, None]


def test_each_substituted_ingredient_is_asked_separately_with_its_neighbours() -> None:
    a = ["정제수", "글리세린", "판테놀", "향료"]
    b = ["정제수", "글리세런", "판데놀", "향료"]

    asked = [s for s in align(a, b) if s.options]

    assert [s.options for s in asked] == [("글리세린", "글리세런"), ("판테놀", "판데놀")]
    assert (asked[0].before, asked[0].after, asked[0].position) == ("정제수", "향료", 2)


def test_split_or_missing_ingredients_are_one_question() -> None:
    split = [s for s in align(["A", "Coco Glucoside", "Z"], ["A", "Coco", "Glucoside", "Z"])]
    missing = [s for s in align(["A", "B", "Z"], ["A", "Z"])]

    assert [s.options for s in split if s.options] == [("Coco Glucoside", "Coco, Glucoside")]
    assert [s.options for s in missing if s.options] == [("B", "")]


def test_resolve_keeps_agreed_names_and_applies_the_choices() -> None:
    segments = align(["A", "B", "C", "D"], ["A", "X", "C", "Y"])

    assert resolve(segments, {0: "X", 1: ""}) == ["A", "X", "C"]
    with pytest.raises(KeyError):
        resolve(segments, {0: "X"})


def clients(reply: str = "Aqua") -> dict[str, FakeVision]:
    return {v: FakeVision([reply, reply], model=HAIKU) for v in ("openai", "anthropic")}


IMAGES = [
    ("small", Image.new("RGB", (280, 280), "white")),
    ("large", Image.new("RGB", (1400, 1400), "white")),
]


def test_drafts_run_largest_first_and_are_saved_one_by_one() -> None:
    saved: list[Draft] = []

    draft_images(IMAGES, clients(), "p", done=set(), save=saved.append)

    assert [(d.image_id, d.vendor) for d in saved] == [
        ("large", "openai"),
        ("large", "anthropic"),
        ("small", "openai"),
        ("small", "anthropic"),
    ]
    assert saved[0].input_tokens == saved[0].estimated_input_tokens
    assert saved[0].cost_usd > 0


def test_already_drafted_images_are_not_paid_for_again() -> None:
    saved: list[Draft] = []

    draft_images(
        IMAGES,
        clients(),
        "p",
        done={("large", "openai"), ("large", "anthropic")},
        save=saved.append,
    )

    assert {d.image_id for d in saved} == {"small"}


class Overcounting(FakeVision):
    def read_text(self, image_jpeg: bytes, prompt: str) -> str:
        text = super().read_text(image_jpeg, prompt)
        self.last_usage = self.last_usage.model_copy(
            update={"input_tokens": self.last_usage.input_tokens * 2}
        )
        return text


def test_a_far_off_token_estimate_stops_the_remaining_calls_but_keeps_the_answer() -> None:
    saved: list[Draft] = []
    both = {"openai": Overcounting(["a"], model=HAIKU), "anthropic": FakeVision([], model=HAIKU)}

    with pytest.raises(EstimateOffError):
        draft_images(IMAGES, both, "p", done=set(), save=saved.append)

    assert [d.text for d in saved] == ["a"]


def test_locate_line_picks_the_line_containing_the_ingredients() -> None:
    lines = [((0, 0, 10, 5), "사용방법"), ((0, 10, 10, 15), "정제수,글리세린,판테놀")]

    assert locate_line(lines, ["글리세린", "판테놀"]) == (0, 10, 10, 15)
    assert locate_line(lines, ["Aqua"]) is None


def test_locate_line_ignores_a_short_accidental_overlap() -> None:
    lines = [((0, 0, 10, 5), "新橋M-SQUARE")]

    assert locate_line(lines, ["Aqua", "Glycerin"]) is None


def test_each_vendor_gets_the_size_it_can_use() -> None:
    both = clients()
    both["openai"].max_edge = 4000
    images = [("wide", Image.new("RGB", (3000, 500), "white"))]

    draft_images(images, both, "p", done=set(), save=lambda d: None)

    assert both["openai"].calls[0].size == (3000, 500)
    assert both["anthropic"].calls[0].size == (2576, 429)


def test_context_comes_only_from_names_both_drafts_agree_on() -> None:
    asked = [s for s in align(["A", "x", "y", "Z"], ["A", "p", "q", "Z"]) if s.options]

    assert [(s.before, s.after) for s in asked] == [("A", "Z"), ("A", "Z")]


def test_a_chosen_block_becomes_separate_ingredients() -> None:
    segments = align(["A", "B", "C", "Z"], ["A", "BC", "Z"])

    assert resolve(segments, {0: "B, C"}) == ["A", "B", "C", "Z"]


def test_an_unbalanced_parenthesis_does_not_glue_ingredients_together() -> None:
    text = "Aqua, Cocos (Coconu Extract, Aleurites Extract, Zingiber Inger) Root"

    assert ingredient_names(text) == [
        "Aqua",
        "Cocos (Coconu Extract",
        "Aleurites Extract",
        "Zingiber Inger) Root",
    ]
    assert ingredient_names("Aqua, CI (77491, 77492), 1,2-Hexanediol") == [
        "Aqua",
        "CI (77491, 77492)",
        "1,2-Hexanediol",
    ]


def test_a_colour_index_list_is_never_split() -> None:
    assert ingredient_names("Aqua, CI (77491, 77492, 77499)") == [
        "Aqua",
        "CI (77491, 77492, 77499)",
    ]


def test_a_dangling_parenthesis_is_split_too() -> None:
    text = "Cocos (Coconu Extract, Aleurites Seed Extract, Zingiber Root Extract"

    assert len(ingredient_names(text)) == 3


ITEM = {"item": 2, "choices": ["판데놀", "판테놀"], "vendors": ["anthropic", "openai"]}


def test_a_numbered_answer_records_the_chosen_draft_and_its_source() -> None:
    row = decision_row("r-ko-01", ITEM, {"choice": 2, "source": "llm_suggested_human_confirmed"})

    assert (row["kind"], row["value"]) == ("openai", "판테놀")
    assert (row["draft_openai"], row["draft_anthropic"]) == ("판테놀", "판데놀")
    assert row["source"] == "llm_suggested_human_confirmed" and row["flags"] == ""


def test_a_typed_answer_keeps_its_value_and_flags() -> None:
    answer = {"choice": "typed", "value": "KAOLIN", "source": "human", "flags": "edge_truncated"}

    row = decision_row("r-latin-14", ITEM, answer)

    assert (row["kind"], row["value"], row["flags"]) == ("typed", "KAOLIN", "edge_truncated")


@pytest.mark.parametrize("answer", [{"choice": 1}, {"choice": "maybe", "source": "human"}])
def test_an_answer_without_a_source_or_with_an_unknown_choice_is_rejected(answer) -> None:
    with pytest.raises((KeyError, ValueError)):
        decision_row("r-ko-01", ITEM, answer)


def test_gold_is_agreed_names_plus_choices_with_flags_matched_by_name() -> None:
    segments = align(["A", "B", "C"], ["A", "X", "C"])

    assert build_gold(segments, {0: "X, Y"}, ["y"]) == (["A", "X", "Y", "C"], ["Y"])
    with pytest.raises(ValueError):
        build_gold(segments, {0: "X"}, ["nope"])


def test_score_counts_repeats_and_reports_truncated_recall_separately() -> None:
    score = score_names(["a", "a", "B C", "z"], ["A", "bc", "d"], truncated=["d", "bc"])

    assert (score.tp, score.fp, score.fn) == (2, 2, 1)
    assert (score.truncated_hit, score.truncated_total) == (1, 2)
    assert score.f1 == pytest.approx(4 / 7)


def test_line_break_hyphens_do_not_make_a_disagreement() -> None:
    segments = align(["SODIUM CHLO- RIDE"], ["Sodium Chloride"])

    assert [(s.options, s.names) for s in segments] == [(None, ("Sodium Chloride",))]


def test_predictions_in_a_disputed_slot_are_neither_right_nor_wrong() -> None:
    segments = align(["A", "x", "C"], ["A", "y", "C"])

    assert score_against(["A", "anything", "C"], segments).model_dump()["fp"] == 0
    extra = score_against(["A", "p", "q", "C"], segments)
    assert (extra.tp, extra.fp, extra.fn) == (2, 1, 0)
    outside = score_against(["q", "A", "C", "r"], segments)
    assert (outside.tp, outside.fp, outside.fn) == (2, 2, 0)
    assert score_against(["A"], segments).fn == 1


def _draft(model: str, text: str) -> Draft:
    return Draft(image_id="i", vendor="v", model=model, text=text, input_tokens=1,
                 output_tokens=1, estimated_input_tokens=1, cost_usd=0)  # fmt: skip


def test_silver_labels_are_built_only_from_the_two_gold_models() -> None:
    sonnet = _draft(config.OCR_GOLD_ANTHROPIC_MODEL, "A, B")

    segments = silver_segments(_draft(config.OCR_GOLD_OPENAI_MODEL, "A, X"), sonnet)

    assert [s.names for s in segments if not s.options] == [("A",)]
    with pytest.raises(ValueError):
        silver_segments(_draft("claude-haiku-5-5", "A, B"), sonnet)


class Truncating(FakeVision):
    def read_text(self, image_jpeg: bytes, prompt: str) -> str:
        raise LLMTruncatedError("cut")


def test_one_truncated_answer_is_reported_and_the_rest_still_run() -> None:
    saved: list[Draft] = []
    failed: list[tuple[str, str]] = []
    both = {"openai": Truncating(model=HAIKU), "anthropic": FakeVision(["a", "b"], model=HAIKU)}

    def note(image_id: str, vendor: str, error: Exception) -> None:
        failed.append((image_id, vendor))

    draft_images(IMAGES, both, "p", done=set(), save=saved.append, on_error=note)

    assert failed == [("large", "openai"), ("small", "openai")]
    assert [d.vendor for d in saved] == ["anthropic", "anthropic"]


def test_silver_gaps_list_what_the_silver_label_loses_or_gets_wrong() -> None:
    segments = align(["A", "B", "Cx", "D"], ["A", "y", "Cx", "D"])

    gaps = silver_gaps(segments, ["a", "B", "C", "D"], truncated=["B", "D"])

    assert gaps.disputed == 1
    assert gaps.missed == ["B", "C"]
    assert gaps.wrong == ["Cx"]
    assert gaps.missed_truncated == ["B"]


def test_silver_scoring_does_not_depend_on_reading_order() -> None:
    segments = align(["A", "B", "C", "D"], ["A", "B", "C", "D"])

    score = score_against(["C", "D", "A", "B"], segments)

    assert (score.tp, score.fp, score.fn) == (4, 0, 0)


def test_actives_listed_one_per_line_are_separate_ingredients() -> None:
    names = ingredient_names("Homosalate 8%\nZinc oxide 7%\n\nAqua, Glycerin")

    assert names == ["Homosalate 8%", "Zinc oxide 7%", "Aqua", "Glycerin"]


def test_footnote_marks_and_their_text_are_not_part_of_a_name() -> None:
    names = ingredient_names("*리모넨, 토코페롤\n* 아미노산 콤플렉스 300ppm 함유")

    assert names == ["리모넨", "토코페롤"]
