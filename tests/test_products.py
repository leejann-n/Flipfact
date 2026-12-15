import pytest

from flipfact.ingest.products import (
    ProductRecord,
    load_records,
    parse_aromatica_page,
    parse_cafe24_page,
    parse_innisfree_page,
    parse_obf_page,
    write_records,
)

INNISFREE_PAGE = (
    "<title>테스트 에센스 | 이니스프리</title>"
    '{"prdAttrNm":"화장품법에 따라 기재 표시하여야하는 모든 성분  ",'
    '"prdAttrTxt":"정제수, 나이아신아마\\r\\n이드, 1,2-헥산다이올"}'
)
INNISFREE_PAGE = INNISFREE_PAGE.replace('"prdAttrNm":', "").replace('"prdAttrTxt":', "")

OBF_PAGE = (
    '<meta property="og:title" content="Shampoo &amp; Co">'
    '<span class="field_value" id="field_categories_value">'
    '<a href="/x">Hair</a>, <a href="/y">Shampoos</a></span>'
    '<div id="panel_ingredients_content" class="c"><div class="panel_text">\n'
    "  water/eau, polyquaterni - um-6, parfum\n </div></div>"
)


def test_innisfree_text_is_kept_verbatim_except_newlines() -> None:
    parsed = parse_innisfree_page(INNISFREE_PAGE)
    assert parsed == ("테스트 에센스", "정제수, 나이아신아마\n이드, 1,2-헥산다이올")


def test_innisfree_without_ingredient_text_returns_none() -> None:
    assert parse_innisfree_page("<title>x | 이니스프리</title>") is None


def test_obf_keeps_source_typos() -> None:
    parsed = parse_obf_page(OBF_PAGE)
    assert parsed == ("Shampoo & Co", "Hair, Shampoos", "water/eau, polyquaterni - um-6, parfum")


def test_roundtrip_and_hash_check(tmp_path) -> None:
    record = ProductRecord(
        product_id="ko-001",
        category="에센스(이름 기반 추정)",
        source_url="https://example.com/p/1",
        accessed="2026-12-15",
        language="ko",
        name="테스트",
        raw_text="정제수, 글리세린\n1,2-헥산다이올",
    )
    path = tmp_path / "raw.txt"
    write_records(path, [record], "# 머리말")
    assert load_records(path) == [record]

    path.write_text(
        path.read_text(encoding="utf-8").replace("글리세린", "글리세롤"), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="해시"):
        load_records(path)


def test_obf_other_language_markup_is_not_part_of_ingredient_text() -> None:
    """Open Beauty Facts는 다른 언어 텍스트에 주석과 <strong> 표지를 붙인다. 성분 원문이 아니다."""
    page = (
        '<div id="panel_ingredients_content"><div class="panel_text">'
        "<!-- text is in a different language than the interface -->\n"
        "              <strong>French: </strong>\n"
        "     Aqua, Parfum, Citric Acid\n </div></div>"
    )
    assert parse_obf_page(page) == ("", "", "Aqua, Parfum, Citric Acid")


def test_cafe24_dye_keeps_multi_part_separators() -> None:
    page = (
        '<meta property="og:title" content="미쟝센 헬로버블 | 미쟝센 한국">'
        "<h2>전성분</h2></div><div><ul><li>제1제 정제수, 레조시놀| 제2제 정제수, "
        "하이드로젠퍼옥사이드<br></li></ul>"
    )
    assert parse_cafe24_page(page) == (
        "미쟝센 헬로버블",
        "제1제 정제수, 레조시놀| 제2제 정제수, 하이드로젠퍼옥사이드",
    )


def test_cafe24_without_ingredient_section_returns_none() -> None:
    assert parse_cafe24_page("<h2>사용방법</h2><li>x</li>") is None


def test_cafe24_editor_box_template() -> None:
    """마몽드 공식몰은 `<p>전성분</p>` 뒤의 editor-box에 텍스트로 싣는다."""
    page = (
        '<meta property="og:title" content="맨 리챠징 로션 | 마몽드 한국">'
        "<h3>Ingredients</h3><p>전성분</p><button></button></div>"
        '<div class="content"><div class="editor-box">정제수, 부틸렌글라이콜, '
        "하이드로제네이티드폴리(C6-14올레핀)\n</div>"
    )
    assert parse_cafe24_page(page) == (
        "맨 리챠징 로션",
        "정제수, 부틸렌글라이콜, 하이드로제네이티드폴리(C6-14올레핀)",
    )


def test_aromatica_ingredient_list_item() -> None:
    page = (
        "<title>로즈마리 샴푸 | 아로마티카</title>"
        '<div class="detail_tooltip"><span>정제수</span><span>글리세린</span></div>'
        "<ul><li><span>전성분</span>"
        "<span>정제수, 로즈마리잎오일(4,630ppm), *리모넨</span></li></ul>"
    )
    assert parse_aromatica_page(page) == (
        "로즈마리 샴푸",
        "정제수, 로즈마리잎오일(4,630ppm), *리모넨",
    )


def test_aromatica_without_ingredient_item_returns_none() -> None:
    assert parse_aromatica_page('<div class="detail_tooltip"><span>정제수</span></div>') is None
