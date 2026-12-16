"""지식 문서 로더 테스트. 거부 규칙은 CLAUDE.md의 방어선이라 케이스마다 확인한다."""

from pathlib import Path

import pytest

from flipfact.rag.knowledge import KnowledgeError, check_knowledge_dir, load_knowledge

GOOD = """\
ingredient_id: ing_001
name_ko: 나이아신아마이드
sections:
  definition:
    - text: 비타민 B3의 아마이드 형태이다.
      source_url: https://example.go.kr/ingredient/1
      source_title: 원료성분정보
      accessed: 2026-12-16
      evidence_locator: 기원 및 정의 항목
  regulation:
    - text: 기능성화장품 고시에 따른 사용기준이 있다.
      source_url: https://www.law.go.kr/x
      source_title: 기능성화장품 심사에 관한 규정
      accessed: 2026-12-16
      evidence_locator: 별표 1
  function:
  skin_fit: []
"""


def write(directory: Path, name: str, body: str) -> Path:
    path = directory / name
    path.write_text(body, encoding="utf-8")
    return path


def test_good_document_loads_and_empty_sections_are_allowed(tmp_path: Path) -> None:
    write(tmp_path, "a.yaml", GOOD)

    (doc,) = load_knowledge(tmp_path)

    assert (doc.ingredient_id, doc.name_ko) == ("ing_001", "나이아신아마이드")
    assert [c.claim_id for c in doc.claims] == ["ing_001/definition/0", "ing_001/regulation/0"]
    assert doc.empty_sections() == ["caution", "function", "skin_fit"]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("비타민 B3의 아마이드 형태이다.", "비타민 B3 [확인필요] 형태이다.", "[확인필요]"),
        ("비타민 B3의 아마이드 형태이다.", "비타민 B3 [ 확인 필요 ] 형태이다.", "[확인필요]"),
        ("      source_url: https://example.go.kr/ingredient/1\n", "", "필수 항목이 없음"),
        ("https://example.go.kr/ingredient/1", "example.go.kr/ingredient/1", r"http\(s\) 형식"),
        ("https://example.go.kr/ingredient/1", "ftp://example.go.kr/x", r"http\(s\) 형식"),
        ("https://example.go.kr/ingredient/1", "https://", r"http\(s\) 형식"),
        ("      source_title: 원료성분정보\n", "      source_title: ' '\n", "source_title"),
        ("      evidence_locator: 기원 및 정의 항목\n", "", "evidence_locator"),
        (
            "accessed: 2026-12-16\n      evidence_locator: 기원",
            "accessed: 어제\n      evidence_locator: 기원",
            "accessed",
        ),
        ("  definition:", "  recommendation:", "알 수 없는 섹션"),
    ],
)
def test_rule_violations_are_rejected_with_file_and_item(
    tmp_path: Path, old: str, new: str, expected: str
) -> None:
    assert old in GOOD
    write(tmp_path, "bad.yaml", GOOD.replace(old, new, 1))

    with pytest.raises(KnowledgeError, match=expected) as caught:
        load_knowledge(tmp_path)

    assert "bad.yaml" in str(caught.value)


def test_one_bad_file_rejects_the_whole_load_not_just_that_file(tmp_path: Path) -> None:
    write(tmp_path, "a.yaml", GOOD)
    write(tmp_path, "b.yaml", GOOD.replace("ing_001", "ing_002").replace("https://www", "www"))

    with pytest.raises(KnowledgeError) as caught:
        load_knowledge(tmp_path)

    assert [p.file for p in caught.value.problems] == ["b.yaml"]
    assert "regulation[0].source_url" in str(caught.value)


def test_unknown_field_and_non_list_section_and_duplicate_id_are_rejected(tmp_path: Path) -> None:
    write(tmp_path, "a.yaml", GOOD)
    write(tmp_path, "b.yaml", GOOD)  # 같은 성분 id
    write(tmp_path, "c.yaml", GOOD.replace("name_ko:", "name:", 1).replace("ing_001", "ing_003"))
    write(tmp_path, "d.yaml", "ingredient_id: ing_004\nname_ko: x\nsections:\n  caution: 문장\n")
    write(
        tmp_path,
        "e.yaml",
        GOOD.replace("      evidence_locator", "      note: x\n      evidence_locator", 1).replace(
            "ing_001", "ing_005"
        ),
    )

    _, problems = check_knowledge_dir(tmp_path)
    text = "\n".join(str(p) for p in problems)

    assert "성분 id 중복: ing_001" in text
    assert "c.yaml name: 알 수 없는 필드" in text
    assert "d.yaml caution: 목록이 아님" in text
    assert "e.yaml definition[0].note" in text


def test_ingredient_id_must_exist_in_master_when_ids_given(tmp_path: Path) -> None:
    write(tmp_path, "a.yaml", GOOD)

    with pytest.raises(KnowledgeError, match="성분 마스터에 없음"):
        load_knowledge(tmp_path, known_ingredient_ids={"ing_other"})
    assert load_knowledge(tmp_path, known_ingredient_ids={"ing_001"})


def test_broken_yaml_is_reported_not_raised_as_yaml_error(tmp_path: Path) -> None:
    write(tmp_path, "a.yaml", "ingredient_id: [unclosed\n")

    with pytest.raises(KnowledgeError, match="YAML을 읽지 못함"):
        load_knowledge(tmp_path)


def test_lint_report_lists_problems_without_raising(tmp_path: Path) -> None:
    from flipfact.rag.lint import lint_report

    write(tmp_path, "a.yaml", GOOD)
    write(tmp_path, "b.yaml", GOOD.replace("ing_001", "ing_002"))  # 같은 문장이 두 번
    write(tmp_path, "c.yaml", GOOD.replace("ing_001", "ing_003").replace("https://www", "www"))

    docs, problems = check_knowledge_dir(tmp_path)
    text = "\n".join(lint_report(docs, problems))

    assert "성분 문서 2개, claim 4개" in text
    assert "섹션 skin_fit(적합 피부): 0/2개 성분에 있음" in text
    assert "같은 문장이 2번 나온다" in text
    assert "로더가 거부할 문제 1건" in text
    assert "c.yaml regulation[0].source_url" in text
