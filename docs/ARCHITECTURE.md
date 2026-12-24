# 아키텍처

**지금 만들어져 있는 것만** 그립니다. 만들지 않은 것은 맨 아래 "아직 없는 것"에 적습니다.

## 전체 흐름

보라색은 LLM을 부르는 곳이고, 나머지는 같은 입력에 같은 결과를 내는 코드입니다(사진 입력의 글자 읽기는 LLM).

```mermaid
flowchart TD
    web["웹 앱 (Streamlit)"] --> limit["분석 서비스<br/>사용 한도, 비용 상한, 비용 기록"]
    web --> wardrobe["내 화장대 검사<br/>루틴 안내, 통념, 반응 기록"]
    mcp["Claude Desktop 등 (MCP 서버)"] --> tools
    mcp --> wardrobe

    limit --> extract["성분 읽기<br/>텍스트 파싱"]
    limit -. 사진 .-> vision["사진 글자 읽기<br/>(비전 LLM)"]
    vision --> extract

    subgraph tools["공통 도구: LLM 없음"]
        normalize["성분 이름 맞추기<br/>정확 일치, 퍼지, 임베딩"]
        rules["규정 검사<br/>별표 1·2"]
        retrieve["성분 지식 검색"]
        normalize --> rules --> retrieve
    end

    extract --> normalize
    wardrobe --> normalize
    retrieve --> draft["설명 작성 (LLM)<br/>문장마다 근거 id"]
    draft --> verify["검증<br/>결정적 규칙 + LLM 판정"]
    verify -. "실패: 최대 2회 다시 작성" .-> draft
    verify --> report["리포트"]
    retrieve -. "키 없음, 의료 질문, 근거 없음" .-> report

    db[("SQLite<br/>성분 사전, 별표 규칙")] --- tools
    vec[("Chroma<br/>지식 문서")] --- retrieve

    classDef llm fill:#e8ddff,stroke:#6b4fbb,color:#222
    class vision,draft,verify llm
```

- **MCP 경로에는 설명 작성과 검증이 없습니다.** 도구 결과를 받은 바깥의 AI가 말하는 내용은 우리가 검증할 수 없습니다([MCP.md](MCP.md)).
- 웹 앱은 같은 프로세스에서 분석 서비스를 직접 부릅니다. 로컬에서는 FastAPI를 거치는 HTTP 모드도 됩니다. API는 공개 배포하지 않았습니다.
- 데이터(SQLite, Chroma, 임베딩 행렬)는 번들로 묶어 GitHub Release에 올리고, 시작할 때 받아 sha256으로 확인합니다(ADR-035).

## 분석 그래프

LangGraph 코드에서 뽑은 노드 그래프는 [`assets/04_agent_graph.md`](assets/04_agent_graph.md)에 있습니다.

`guard → extract → normalize → check_rules → retrieve → draft_report → verify → finalize`

## 핵심 데이터 모델 (Pydantic)

- `Ingredient`: id, name_ko, name_inci, cas_no, aliases[], functions[]
- `RegulationRule`: id, ingredient_id, type(prohibited|restricted), limit, condition, source(고시명·별표·기준일)
- `Evidence`: source_id, source_type(regulation|dictionary|knowledge), text, url
- `Claim`: text, polarity(positive|caution|info), source_ids[]
- `AnalysisReport`: product_name, matched[], unmatched[], violations[], claims[], uncertainty_notes[]
- `Profile`: pregnant_or_nursing, allergies[] (피부 타입·고민은 그 값을 쓰는 출처 있는 규칙이 없어 저장하지 않는다)
- `Wardrobe`: schema_version, profile, products[] (이름·유형·아침/저녁·성분 이름·반응). 서버에 저장하지 않고 JSON으로 내보내고 불러온다
- `RoutineNotice`: rule_id, strength(prohibit|caution), certainty(applies|may_apply), product_ids[], message, source_url, source_title (심각도 없음, ADR-045)

## 설계 원칙

1. **결정적 레이어와 생성 레이어 분리**: 정규화와 규정 검사는 같은 입력이면 항상 같은 결과를 낸다.
2. **근거 ID 체인**: Evidence에서 Claim, Claim에서 UI 각주로 이어진다. 출처를 클릭할 수 있다.
3. **도구는 순수 함수 + 얇은 어댑터**: 같은 함수를 LangGraph, FastAPI, MCP에서 재사용한다.
4. **평가 가능성**: 노드마다 입출력을 로그로 남겨서 단계별 평가를 할 수 있다.
5. **외부 호출은 `clients/`로 일원화**: LLM, HTTP API, OCR 라이브러리, 비전 LLM 호출은 모두 `clients/`에 둔다. `ocr/`에는 이미지 전처리와 인터페이스(`base.py`)만 있고, 구현체는 `clients/`의 클라이언트를 주입받는다. 덕분에 테스트에서 외부 호출 전체를 mock으로 바꿀 수 있다.
6. **직접 작성한 데이터는 로더가 검문한다**: 지식 문서(`data/raw/knowledge/`)와 루틴 규칙(`data/raw/rules/`)은 `[확인필요]`가 남았거나 출처 URL이 없는 항목을 로더·인덱서가 에러로 거부한다. 근거 없는 문장이 근거 체인(Evidence)에 들어가는 것을 구조로 막는다.

## 주요 결정

전체 목록은 [`DECISIONS.md`](DECISIONS.md)(GitHub의 목차 버튼으로 제목을 볼 수 있습니다)에 있습니다.

| ADR | 결정 |
|---|---|
| 001 | 사실 판단은 규칙 기반 도구, LLM은 종합만 |
| 007 | 별표 파싱은 사람 표본 대신 HWPX·PDF 전수 이중 대조 |
| 012 | 불확실한 매칭은 규정 판정에 쓰지 않는다 |
| 019 | 검증은 결정적 검사 먼저, LLM 판정은 보조 |
| 035 | 데이터는 번들로 배포하고 해시로 검증 |
| 036 | 공개 데모의 비용 보호와 사진 개인정보 |
| 044 | 알레르기 확장: 목표·지표를 코드 전에 고정 |
| 046 | MCP 서버는 얇은 어댑터, 보장할 수 없는 것을 밝힌다 |
| 047 | Docker는 FastAPI를 공개 배포할 때 다시 본다 |

## 아직 없는 것

- Supervisor와 의도별 에이전트(비교·추천·Q&A), 회수·판매중지 알림: Phase 09
- 트레이싱과 비용·지연 대시보드: Phase 11 (지금은 요청별 비용 기록만 있습니다)
- 인사이트 대시보드: Phase 12 (보류)
