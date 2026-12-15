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
- `SkinProfile`: skin_type, concerns[], known_irritants[], notes
- `RoutineConflict`: rule_id, products[], ingredients[], time_slot, severity, source_id

## 설계 원칙

1. **결정적 레이어와 생성 레이어 분리**: 정규화와 규정 검사는 같은 입력이면 항상 같은 결과를 낸다.
2. **근거 ID 체인**: Evidence에서 Claim, Claim에서 UI 각주로 이어진다. 출처를 클릭할 수 있다.
3. **도구는 순수 함수 + 얇은 어댑터**: 같은 함수를 LangGraph, FastAPI, MCP에서 재사용한다.
4. **평가 가능성**: 노드마다 입출력을 로그로 남겨서 단계별 평가를 할 수 있다.
5. **외부 호출은 `clients/`로 일원화**: LLM, HTTP API, OCR 라이브러리, 비전 LLM 호출은 모두 `clients/`에 둔다. `ocr/`에는 이미지 전처리와 인터페이스(`base.py`)만 있고, 구현체는 `clients/`의 클라이언트를 주입받는다. 덕분에 테스트에서 외부 호출 전체를 mock으로 바꿀 수 있다.
6. **직접 작성한 데이터는 로더가 검문한다**: 지식 문서(`data/raw/knowledge/`)와 루틴 규칙(`data/raw/rules/`)은 `[확인필요]`가 남았거나 출처 URL이 없는 항목을 로더·인덱서가 에러로 거부한다. 근거 없는 문장이 근거 체인(Evidence)에 들어가는 것을 구조로 막는다.
