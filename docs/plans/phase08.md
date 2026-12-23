# Phase 08 묶음 2: 프로필·화장대·반응 기록 (+ 루틴 안내, 통념 체크)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (or subagent-driven-development) task-by-task. Steps use checkbox syntax.

**Goal:** 분석한 제품을 화장대에 모아 AM/PM 루틴을 만들고, 반응 기록에서 의심 성분 후보를 보여 주며, 출처 있는 루틴 안내와 통념 체크를 덧붙인다.

**Architecture:** 모든 판정은 `personalize/`의 결정적 코드가 하고 LLM은 쓰지 않는다. 화장대는 JSON 문서 하나(`Wardrobe`)이며 서버는 저장하지 않는다. 화면은 `st.session_state`에 들고 있고(Streamlit은 조작할 때마다 스크립트를 다시 실행하므로, 값을 남기려면 세션 상태가 필요하다), 검사는 API와 UI가 같은 서비스를 부른다.

**Tech Stack:** Python 3.12, Pydantic v2, FastAPI, Streamlit, pytest (새 의존성 없음)

**Spec:** `docs/DECISIONS.md` ADR-045, `docs/prompts/08_personalize.md` (충돌하면 ADR-045가 우선)

## 결정 (사용자 승인 2026-12-23)

- AAD 규칙(레티놀↔각질 제거)을 넣는다. 원문 없이 우리 말 요약 + 출처 링크·표시. 규칙은 7개.
- 로컬도 JSON만 쓴다. SQLite 없음.
- 시트릭애씨드는 AHA 대상에서 제외하고 화면에 제외했다고 밝힌다.
- 마지막 리뷰는 구현 과정을 모르는 별도 리뷰어가 한다.

## Global Constraints

- 루틴 규칙은 화장품 7개. 처방약 규칙 없음.
- 루틴 검사는 정확도 지표를 만들지 않는다. 테스트 통과를 정확도라고 부르지 않는다.
- 심각도 칸 없음. `strength: Literal["prohibit", "caution"]`만.
- 화면 문구는 존댓말. 원문을 길게 옮기지 않고 짧은 요약 + 출처 링크.
- 출처 URL이 없거나 `[확인필요]`가 남은 항목은 로더가 **파일 전체를** 에러로 거부한다. 우회 옵션 없음.
- 프로필·화장대·반응 기록은 서버 디스크·로그에 남기지 않고 LLM에 보내지 않는다.
- 결과가 없어도 "안전", "문제없음", "충돌 없음"이라고 말하지 않는다.
- 상수는 `config.py`: `WARDROBE_MAX_PRODUCTS=30`, `WARDROBE_MAX_FILE_BYTES=200_000`, `WARDROBE_MAX_NAME_CHARS=60`, `WARDROBE_MAX_INGREDIENTS=150`, `WARDROBE_MAX_INGREDIENT_CHARS=100`, `REACTION_MIN_TROUBLE=2`.
- 커밋 메시지는 Conventional Commits. 테스트는 외부 호출 없음.

## Review Focus

1. 성분을 못 읽은 제품이 있을 때: 안내가 없는 것이 "괜찮다"로 읽히면 안 된다. 제품별 미확인 개수를 보인다 (Task 4, 7).
2. 손상됐거나 손으로 고친 JSON 불러오기: 앱이 죽지 않고, 현재 화장대를 그대로 둔 채 이유를 말한다 (Task 2).
3. 제품 유형이 "기타"인 AHA 제품: 안내를 빼지 않고 "해당할 수 있습니다"로 보인다 (Task 4).
4. 불러오기 파일이 업로더에 남아 다시 실행될 때마다 편집 내용을 덮어쓰기: 버튼을 눌렀을 때 한 번만 적용한다 (Task 7).
5. 같은 제품을 두 번 등록: 반응 분석에서 두 번 세지 않는다 (Task 6).

## 파일 구조

| 파일 | 책임 |
|---|---|
| `src/flipfact/personalize/wardrobe.py` (새) | `Wardrobe` 모델, JSON 내보내기·불러오기 |
| `src/flipfact/personalize/rules_loader.py` (새) | 규칙·통념 yaml 로드와 거부 |
| `data/raw/rules/routine_rules.yaml`, `myth_checks.yaml` (새, 커밋) | 성분 묶음과 규칙 / 통념과 조사 기록 |
| `src/flipfact/personalize/routine_checker.py` (새) | 규칙·통념 적용 |
| `src/flipfact/personalize/reaction.py` (새) | 반응 기록 집계 |
| `src/flipfact/service/wardrobe.py` (새) | 정규화 후 위 셋을 묶는 서비스 |
| `src/flipfact/api/main.py`, `api/remote.py` (수정) | `POST /wardrobe/check` (저장 없음) |
| `src/flipfact/ui/wardrobe_tab.py` (새), `ui/page.py` (수정) | "내 화장대" 탭 |
| `scripts/lint_rules.py` (새) | 미검수 항목 보고(로딩하지 않음) |

---

### Task 1: 문서의 목표 정리 (승인 직후, 코드 전)

**Files:** Modify `docs/PRD.md`(성공 지표의 루틴 95% 줄, B3 설명), `docs/EVAL_PLAN.md`(routine 행과 분할 설명), `docs/ROADMAP.md`, `docs/prompts/08_personalize.md`(머리에 "ADR-045가 우선"), `docs/DECISIONS.md`(ADR-045 상태 → 채택, Q1~Q3 답), `src/flipfact/eval/run.py`; Test `tests/test_eval_suites.py`

- [ ] 테스트: `NOT_IMPLEMENTED`에 `"routine"`이 없고 `run.main(["--suite", "routine"])`은 알 수 없는 suite로 끝난다
- [ ] `uv run pytest tests/test_eval_suites.py -q` → 실패 확인, `run.py`에서 routine 항목 제거, 통과 확인
- [ ] 문서 수정. PRD에는 지운 목표를 흔적 없이 없애지 않고 "ADR-045로 지표에서 제외(측정 전)"라고 남긴다
- [ ] 커밋 `docs: 루틴 검사를 지표에서 안내 기능으로 바꾼다 (ADR-045)`

### Task 2: 화장대 모델과 JSON 내보내기·불러오기

**Files:** Create `personalize/wardrobe.py`; Modify `config.py`; Test `tests/test_wardrobe.py`

**Produces:**
- `ProductType(StrEnum)`: `LEAVE_ON_SKIN, RINSE_OFF_SKIN, SUNSCREEN, ASTRINGENT, PERFUME, ANTIPERSPIRANT, DEODORANT, SOAP, DEPILATORY, DEPILATORY_WAX, HAIR_DYE, BLEACH, PERM, STRAIGHTENER, HAIR_OTHER, SCRUB, OTHER` (사용자가 고른다. 성분으로 추측하지 않는다)
- `Product(id: str, name: str, product_type: ProductType, slots: list[Literal["am","pm"]], ingredients: list[str], reaction: Literal["trouble","ok"] | None = None)` (`slots`가 비면 "가끔 사용")
- `Wardrobe(schema_version: Literal[1] = 1, profile: Profile, products: list[Product])`, `extra="forbid"`
- `export_wardrobe(w: Wardrobe) -> str`, `import_wardrobe(data: bytes) -> Wardrobe` (실패는 `WardrobeError(message)`)

파일에는 성분 **이름**만 담고 `ingredient_id`는 담지 않는다. 불러온 뒤 다시 정규화해야 결과가 데이터 버전에 맞고, 파일로 id를 주입할 수 없다.

- [ ] 테스트
```python
def test_round_trip(sample):
    assert import_wardrobe(export_wardrobe(sample).encode()) == sample

@pytest.mark.parametrize("data", [b"", b"{", b"[]", b'{"schema_version": 2}', b"\xff\xfe",
                                  b"x" * 200_001, b"[" * 100_000])
def test_rejects_broken_file(data):
    with pytest.raises(WardrobeError):
        import_wardrobe(data)

def test_rejects_unknown_field_and_over_limit(sample): ...  # extra 키, 제품 31개, 이름 61자 → WardrobeError
def test_duplicate_id_rejected(sample): ...                 # 같은 id 두 개 → WardrobeError
```
- [ ] 실패 확인 → 구현(크기 검사를 파싱보다 먼저, 오류 메시지에 파일 내용을 싣지 않음) → 통과
- [ ] 커밋 `feat: 화장대 모델과 JSON 내보내기·불러오기`

### Task 3: 규칙 로더와 규칙 파일

**Files:** Create `personalize/rules_loader.py`, `data/raw/rules/routine_rules.yaml`, `myth_checks.yaml`, `scripts/lint_rules.py`; Test `tests/test_rules_loader.py`, `tests/fixtures/rules/`

**Consumes:** `ProductType`

**Produces:**
- `Side(group: str | None, product_types: frozenset[ProductType])`
- `RoutineRule(id, strength: Literal["prohibit","caution"], trigger: Side, partner: Side, summary: str, source_url: HttpUrl, source_title: str, accessed: date, evidence_locator: str)`
- `IngredientGroup(id, members: list[str], source_url: HttpUrl)`
- `Myth(id, groups: list[str], claim: str, checked_on: date, searched: list[SearchedSource])`, `SearchedSource(title: str, url: HttpUrl | None, how: str)`
- `load_rules(path) -> RuleSet`, `load_myths(path) -> list[Myth]`

규칙 7개의 `strength`: AHA=caution, 제모제↔땀·향수·수렴=prohibit, 제모제↔비누=caution, 체취↔제모=prohibit, 염모↔펌=prohibit, 탈색↔펌=prohibit, 레티놀↔각질=caution.

성분 묶음은 **항목마다 출처를 열어 확인한 것만** 넣는다. 후보: AHA(글라이콜릭·락틱·만델릭·말릭·타타릭애씨드. 시트릭애씨드는 제외), BHA(살리실릭애씨드), 레티놀(레티놀만. 레티날·에스터는 출처가 말하지 않는다), 치오글라이콜릭애씨드, 비타민C(아스코빅애시드만. 유도체는 통념의 대상인지 불분명), 나이아신아마이드. 출처를 못 찾은 성분은 빼고 보고한다.

`searched`에는 실제로 한 것만 적는다: 주의사항 고시 별표 1, 시행규칙 별표 3, AAD 페이지, 2026-12-23 웹 검색(대한피부과학회 사이트는 직접 뒤지지 않음).

- [ ] 테스트
```python
def test_valid_file_loads(): assert len(load_rules(FIX / "ok.yaml").rules) == 2

@pytest.mark.parametrize("name", ["needs_check", "no_url", "bad_url", "severity_key",
                                  "unknown_group", "duplicate_id"])
def test_whole_file_rejected(name):
    with pytest.raises(RuleLoadError):
        load_rules(FIX / f"{name}.yaml")

def test_myth_without_searched_rejected(): ...   # searched: [] → RuleLoadError
def test_repo_rules():
    assert {r.id for r in load_rules(RULES).rules} == EXPECTED_IDS      # 7개 id를 적어 둔다
def test_group_members_resolve(normalizer_fixture): ...  # 모든 member가 확정 매칭
```
`ok.yaml` 외의 fixture는 정상 규칙 1개 + 잘못된 규칙 1개로 만들어 "일부만 건너뛰지 않음"을 확인한다.
- [ ] 실패 확인 → 구현 → 통과
- [ ] 규칙 파일 초안을 `[확인필요]`와 함께 작성하고 lint로 목록 출력 → **사용자 검수** (원문 대조표를 함께 드린다. 검수 전에는 `test_repo_rules`가 실패하는 것이 정상이고 커밋하지 않는다)
- [ ] 커밋 `feat: 루틴 규칙·통념 파일과 로더`

### Task 4: 루틴 안내

**Files:** Create `personalize/routine_checker.py`; Test `tests/test_routine_checker.py`

**Consumes:** Task 2, 3, `check_allergy(name, tokens, matcher, same=...)`(성분 존재 판정을 재사용: `found` → 있음, `uncertain` → 있을 수 있음)

**Produces:**
- `AnalyzedProduct(product: Product, tokens: list[TokenAnalysis])`
- `RoutineNotice(rule_id, strength, certainty: Literal["applies","may_apply"], product_ids: list[str], message: str, source_url: str, source_title: str)`
- `check_routine(products: list[AnalyzedProduct], rules: RuleSet, matcher, same) -> list[RoutineNotice]`

동작:
- AHA 규칙은 AHA 제품 하나만 있어도 뜬다(상대인 자외선 차단제를 쓰라는 문구다). 씻어내는 제품·두발용 유형은 제외, `OTHER`는 `may_apply`. 농도를 모르므로 `certainty`는 항상 `may_apply`이고 "0.5% 이하 제품은 제외됩니다"를 붙인다. 아침에 `SUNSCREEN`이 있어도 안내를 없애지 않고 "아침에 등록한 자외선 차단제가 있습니다/없습니다"만 덧붙인다.
- `SCRUB`은 씻어내는 제품으로 본다.
- 레티놀↔각질 제거는 **한 제품에 둘 다 있어도** 뜬다(테스트 `test_retinol_and_aha_in_one_product`). 제품 유형끼리의 규칙(제모제, 펌 등)은 서로 다른 두 제품이 화장대에 있을 때 뜬다. 24시간·1주 같은 간격은 날짜를 기록하지 않으므로 판정하지 않고 요약 문장에 조건으로 적는다.
- 각질 제거 = AHA·BHA 성분 또는 `SCRUB` 유형.

- [ ] 테스트: 규칙 7개마다 `test_<rule>_fires`, `test_<rule>_silent`(조건 하나를 뺀 경우)를 파라미터화한 표로 작성. 추가:
```python
def test_aha_rinse_off_silent(): assert check(aha("RINSE_OFF_SKIN")) == []
def test_aha_always_may_apply(): assert all(check(aha(t))[0].certainty == "may_apply" for t in ("LEAVE_ON_SKIN", "OTHER"))
def test_citric_acid_alone_silent(): assert check(citric_only_leave_on) == []
def test_aha_other_type_may_apply(): assert check(aha("OTHER"))[0].certainty == "may_apply"
def test_aha_with_sunscreen_still_shown(): assert len(check(aha_leave_on, sunscreen_am)) == 1
def test_every_notice_has_source(): assert all(n.source_url for n in check(*all_products))
def test_no_reassuring_words():
    assert not any(w in n.message for n in check(*all_products) for w in ("안전", "괜찮", "문제없"))
```
- [ ] 실패 확인 → 구현 → 통과
- [ ] 커밋 `feat: 출처 있는 루틴 안내`

### Task 5: 통념 체크

**Files:** Modify `personalize/routine_checker.py`; Test `tests/test_myth_check.py`

**Produces:** `MythNotice(myth_id, message: str, checked_on: date, searched: list[SearchedSource])`, `check_myths(products, myths, matcher, same) -> list[MythNotice]`

- 조합 통념 둘: 두 묶음이 **같은 시간대(am 또는 pm)**에 있을 때(한 제품에 둘 다 든 경우 포함).
- "비타민C는 아침": 비타민C 제품이 루틴(am/pm)에 있을 때.
- 문구(고정, `claim`만 바뀐다):
  > "{claim}"는 이야기를 뒷받침하는 공식 근거를 찾지 못했습니다. 근거가 없다는 뜻은 아닙니다. 함께 쓰거나 언제 써야 하는지는 이 서비스가 판단하지 않습니다. (조사일 {checked_on})

- [ ] 테스트
```python
def test_message_is_exact():
    assert check(vit_c_am, retinol_am)[0].message == (
        '"비타민C와 레티놀은 함께 쓰지 말아야 한다"는 이야기를 뒷받침하는 공식 근거를 찾지 못했습니다. '
        "근거가 없다는 뜻은 아닙니다. 함께 쓰거나 언제 써야 하는지는 이 서비스가 판단하지 않습니다. "
        "(조사일 2026-12-23)")
def test_different_slots_silent(): ...   # 비타민C am, 레티놀 pm → 조합 통념 없음 ("아침" 통념만)
def test_not_reassuring(): ...           # "안전", "괜찮", "문제없", "상관없", "써도 됩니다" 없음
```
- [ ] 실패 확인 → 구현 → 통과 → 커밋 `feat: 통념 체크`

### Task 6: 반응 기록 분석

**Files:** Create `personalize/reaction.py`, `docs/REACTION_ANALYSIS.md`(1쪽: 방법과 한계); Test `tests/test_reaction.py`

**Produces:** `Candidate(ingredient_id, name, trouble_count: int, trouble_total: int)`, `ReactionResult(status: Literal["ok","need_more_trouble","need_ok","none_found"], candidates: list[Candidate], unidentified_count: int)`, `find_suspects(products: list[AnalyzedProduct], same) -> ReactionResult`

방법: 확정 식별된 성분 중 **문제 제품 2개 이상에 있고 괜찮았던 제품에는 하나도 없는 것**을 개수순으로. 같은 성분은 id 또는 CAS. 성분 목록이 같은 제품은 하나로 센다. 표본이 작아 유의성 검정은 하지 않는다("몇 개 중 몇 개"만 말한다).

- [ ] 테스트
```python
def test_common_in_trouble_absent_in_ok(): assert names(find(t1, t2, ok1)) == ["A"]
def test_present_in_ok_excluded(): assert "정제수" not in names(find(t1, t2, ok1))
def test_one_trouble(): assert find(t1, ok1).status == "need_more_trouble"
def test_no_ok_product(): assert find(t1, t2).status == "need_ok" and not find(t1, t2).candidates
def test_same_product_twice_counts_once(): assert find(t1, t1_copy, ok1).status == "need_more_trouble"
def test_uncertain_tokens_counted_not_used(): assert find(t1u, t2u, ok1).unidentified_count == 2
```
- [ ] 실패 확인 → 구현 → 통과
- [ ] 문서: 방법, 한계(표본, 농도 모름, 다른 원인, 진단 아님), 화면 문구
- [ ] 커밋 `feat: 반응 기록에서 의심 성분 후보`

### Task 7: 서비스·API·화면

**Files:** Create `service/wardrobe.py`, `ui/wardrobe_tab.py`; Modify `api/main.py`, `api/remote.py`, `ui/page.py`; Test `tests/test_wardrobe_service.py`, `tests/test_api.py`, `tests/test_app_entry.py`

**Produces:** `WardrobeReport(routine: list[RoutineNotice], myths: list[MythNotice], reaction: ReactionResult, unidentified: dict[str, int], profile_notes: list[str])`, `WardrobeService.check(w: Wardrobe) -> WardrobeReport`, `POST /wardrobe/check`(본문 `Wardrobe`)

- 등록: "직접 분석" 결과 아래 "내 화장대에 추가"(이름·유형·아침/저녁). 분석에서 인식한 이름을 그대로 담는다. 추가 분석 호출 없음.
- 프로필(임신·수유, 알레르기)은 화장대와 함께 저장하고 직접 분석의 입력 칸 기본값으로 쓴다. 알레르기는 화장대 제품 전체에 기존 `profile_notes`를 적용한다.
- 루틴 안내 영역에 항상: "시트릭애씨드는 pH 조절용으로 흔히 쓰여 AHA 안내 대상에서 제외했습니다."
- 화면: 탭 "내 화장대"에 제품 목록, 루틴 안내, 통념 체크(조사 범위는 접어서), 반응 기록, 내보내기·불러오기. 상단 고정 문구: "화장대는 서버에 저장하지 않습니다. 새로고침하면 사라지니 파일로 내보내 두세요."
- 루틴 안내가 없을 때: "확인한 규칙 7개 중 해당하는 안내가 없습니다. 다른 주의할 점이 없다는 뜻은 아닙니다."
- LLM·에이전트 그래프에는 연결하지 않는다(지금의 프로필 처리와 같다).

- [ ] 테스트
```python
def test_service_reports_unidentified_per_product(): ...   # 못 읽은 성분 수가 제품 id별로
def test_endpoint_writes_nothing(tmp_path, caplog): ...    # 새 파일 없음, 로그에 성분명·알레르기 없음
def test_endpoint_rejects_over_limit(): ...                # 31개 → 422, 통일된 에러 형식
def test_import_applies_once_on_button(app): ...           # 불러온 뒤 삭제 → rerun해도 되살아나지 않음
def test_broken_import_keeps_wardrobe(app): ...
def test_product_name_is_escaped(app): ...                 # "<img onerror=...>"가 태그로 그려지지 않음
def test_empty_routine_message(app): ...                   # 위 고정 문구
```
- [ ] 실패 확인 → 구현 → 통과
- [ ] `uv run python scripts/serve_local.py ui`로 띄워 확인(127.0.0.1): 등록 → 안내 → 내보내기 → 새로고침 → 불러오기
- [ ] `uv run pytest -q`, `uv run ruff check .`, `uv run python -X utf8 -m flipfact.eval.gate`
- [ ] 커밋 `feat: 내 화장대 화면과 API`

### Task 8: 마무리

- [ ] 배포본 확인: `data/raw/rules/`가 커밋돼 Cloud에서 읽히는지(새 클론에서 앱 시작 테스트), `release/public_check` 통과
- [ ] `docs/PROGRESS.md`, `ROADMAP.md`, `ARCHITECTURE.md` 갱신 (`/wrap`)

## 이번에 하지 않는 것

- 대화 중 "향료에 예민해" → 프로필 변경 제안 (입력에서 뜻을 뽑아야 해서 별도 설계. 백로그)
- 피부 타입·고민 저장 (지금은 그 값을 쓰는 출처 있는 규칙이 없다)
- 사용 날짜 기록과 24시간·1주 간격 판정
- 처방약 규칙, 루틴 정확도 평가셋
