# 아키텍처

## 전체 흐름

```
[Streamlit UI] ──HTTP──> [FastAPI] ──> [Supervisor Agent (LangGraph)]
                                              │ 의도 분류
          ┌───────────────┬───────────────┬───┴──────────┬───────────────┐
          ▼               ▼               ▼              ▼               ▼
   Analyze Agent    Routine Agent    Compare Agent   Recommend Agent   QA Agent
          │               │               │              │          (가드레일)
          └───────────────┴──── 공통 도구 레이어 ────┴──────────────┘
                               │
     ┌──────────────┬──────────┼──────────────┬───────────────┐
     ▼              ▼          ▼              ▼               ▼
  OCR 도구     정규화 도구   규정 검사 도구   지식 검색(RAG)   프로필/메모리
  (ocr/*)     (normalize/)  (regulation/)    (rag/)        (personalize/)
  *ocr/는 전처리·인터페이스만, 실제 OCR·비전 LLM 호출은 clients/
                 │              │              │
              SQLite          SQLite        ChromaDB
          (성분사전·별칭)   (별표1·2 규칙)  (성분 지식 청크)

  같은 도구 레이어를 MCP 서버(mcp_server/)로도 노출
  모든 LLM·도구 호출은 observability/ 트레이서를 통과
```

## Analyze Agent 그래프 (핵심)

```
START
  → extract        : 입력이 이미지면 OCR, 텍스트면 파싱 → raw_ingredients[]
  → normalize      : 정규화 도구 → matched[], unmatched[]
  → check_rules    : 규정 검사 도구 → violations[] (LLM 미사용)
  → retrieve       : 매칭된 성분 + 피부 고민으로 RAG 검색 → evidence[]
  → draft_report   : LLM이 프로필 + 위 결과로 구조화 리포트 작성 (claims마다 source_id)
  → verify         : 각 claim의 source_id가 실제 evidence에 있는지, 내용이 일치하는지 검사
       ├─ 통과 → END
       └─ 실패 → draft_report (최대 2회 재시도, 이후 해당 claim 제거)
```

## 핵심 데이터 모델 (Pydantic)

- `Ingredient`: id, name_ko, name_inci, cas_no, aliases[], functions[]
- `RegulationRule`: id, ingredient_id, type(prohibited|restricted), limit, condition, source(고시명·별표·기준일)
- `Evidence`: source_id, source_type(regulation|dictionary|knowledge), text, url
- `Claim`: text, polarity(positive|caution|info), source_ids[]
- `AnalysisReport`: product_name, matched[], unmatched[], violations[], claims[], uncertainty_notes[]
- `Profile`: pregnant_or_nursing, allergies[] (피부 타입·고민은 그 값을 쓰는 출처 있는 규칙이 없어 저장하지 않는다)
- `Wardrobe`: schema_version, profile, products[] (이름·유형·아침/저녁·성분 이름·반응). 서버에 저장하지 않고 JSON으로 내보내고 불러온다
- `RoutineNotice`: rule_id, strength(prohibit|caution), certainty(applies|may_apply), product_ids[], message, source_url, source_title (심각도 없음, ADR-045)

## 화장대 검사 (LLM 미사용)

```
Streamlit "내 화장대" 또는 POST /wardrobe/check
  → service/wardrobe.py : 성분 이름 정규화
  → personalize/ : 루틴 안내(rules_loader + routine_checker), 통념 체크, 반응 기록(reaction), 알레르기
  → WardrobeReport (저장·로그 없음)
```

에이전트 그래프를 거치지 않는다. 판정이 모두 규칙 조회라 LLM이 할 일이 없기 때문이다.

## 설계 원칙

1. **결정적 레이어와 생성 레이어 분리**: 정규화와 규정 검사는 같은 입력이면 항상 같은 결과를 낸다.
2. **근거 ID 체인**: Evidence에서 Claim, Claim에서 UI 각주로 이어진다. 출처를 클릭할 수 있다.
3. **도구는 순수 함수 + 얇은 어댑터**: 같은 함수를 LangGraph, FastAPI, MCP에서 재사용한다.
4. **평가 가능성**: 노드마다 입출력을 로그로 남겨서 단계별 평가를 할 수 있다.
5. **외부 호출은 `clients/`로 일원화**: LLM, HTTP API, OCR 라이브러리, 비전 LLM 호출은 모두 `clients/`에 둔다. `ocr/`에는 이미지 전처리와 인터페이스(`base.py`)만 있고, 구현체는 `clients/`의 클라이언트를 주입받는다. 덕분에 테스트에서 외부 호출 전체를 mock으로 바꿀 수 있다.
6. **직접 작성한 데이터는 로더가 검문한다**: 지식 문서(`data/raw/knowledge/`)와 루틴 규칙(`data/raw/rules/`)은 `[확인필요]`가 남았거나 출처 URL이 없는 항목을 로더·인덱서가 에러로 거부한다. 근거 없는 문장이 근거 체인(Evidence)에 들어가는 것을 구조로 막는다.
