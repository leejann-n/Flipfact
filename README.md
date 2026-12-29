[![CI](https://github.com/leejann-n/Flipfact/actions/workflows/ci.yml/badge.svg)](https://github.com/leejann-n/Flipfact/actions/workflows/ci.yml)

# FlipFact

> **Flip it. Get the facts.** — 뒤집으면, 팩트가 보인다

화장품 전성분표를 넣으면 **식약처 고시 규칙이 판정하고, AI는 그 결과를 설명만** 하는 성분 분석 에이전트입니다.

**써 보기: [flipfact.streamlit.app](https://flipfact.streamlit.app)** · "예시 보기" 탭은 입력 없이 바로 볼 수 있습니다.
<br><sub>잠들어 있으면 깨우기 버튼을 누른 뒤 30~40초쯤 기다려 주세요. 직접 분석에는 하루 사용 한도가 있습니다.</sub>

![FlipFact 데모: 전성분표의 형광펜 성분을 누르면 카드가 뒤집혀 고시 번호·한도·출처가 보인다](docs/assets/07_ui_demo.gif)

## 핵심 수치

튜닝에 쓰지 않은 test 평가셋 기준입니다.

| 무엇을 | 결과 | 읽을 때 주의 |
|---|---|---|
| 성분 이름 맞추기 | 정확도 **99.8%** (631/632) | 정확 일치만으로도 99.5%라 실제 성분표는 대부분 쉬운 경우입니다. 영문 단어 순서가 바뀐 표기 같은 어려운 경우는 합성 스트레스 테스트에서 8%(퍼지까지) → 95%(임베딩 추가) |
| 금지·제한 성분 찾기 (실제 제품 기준) | 재현율 **88.9%** (16/18, 95% 구간 67~97%) | **목표 100% 미달.** 평가 건수가 작습니다 |
| 알레르기 성분 표시 | **오탐 0/80, 안내 없이 놓침 1/80** | 확정해서 찾은 비율은 **57.5%로 목표 미달.** 놓친 34건 중 33건은 "확인 못함·불확실"로 알립니다 |
| 질문의 의도 나누기 ("물어보기") | LLM 라우터 test 정확도 **99.4%** (60문장 3회), 규칙 라우터는 75.0% | **test 문장도 AI가 작성했습니다.** 실제 사용자 질문에서의 성능은 모릅니다 |
| 의료 질문 알아채기 | 의료 질문 10개 중 **5개를 놓침**, 아닌 질문 10개 중 2개를 잘못 걸음 | **알려진 한계.** 그래서 "물어보기"의 모든 답에 의료 안내를 붙입니다. 이 값은 이후의 낱말 경계 수정 전 코드로 잰 것입니다 |

**분석 1건에 얼마, 몇 초** (AI 설명 켬, Haiku 5.5, 2026-12-29, dev 평가 케이스)

| | p50 | p95 | 평균 비용 |
|---|---|---|---|
| AI 설명 포함 (45건) | **6.8초** | **17.4초** | **$0.0015** (최대 $0.0049) |
| 판정과 근거만 (54건) | 0.04초 | 0.07초 | $0 |

**개발 PC에서 잰 값이라 배포 앱의 시간이 아니고**, 비용은 토큰 수 × 단가의 추정입니다(청구액과 대조하지 못함). p95는 설명이 근거 검증에서 걸려 다시 쓰는 경우가 끌어올립니다(1회 작성 중앙값 5.4초, 3회 17.4초). 사진 읽기와 "물어보기" 값은 [EVALUATION.md](docs/EVALUATION.md)에 있습니다.

![노드별 지연](docs/assets/11_latency.png)

**→ 평가 방법과 전체 결과(미달·미측정 포함): [docs/EVALUATION.md](docs/EVALUATION.md)**

## 무엇이 다른가

- **판정은 규칙이 합니다.** 금지·제한 여부, 성분명 매칭, 한도 값은 LLM이 정하지 않습니다. 같은 입력이면 같은 결과입니다.
- **설명은 LLM이 합니다.** 문장마다 근거 id가 있어야 하고, 규칙 검사와 LLM 판정을 거칩니다. 다만 뜻이 어긋난 문장까지 모두 막지는 못합니다.
- **모르면 모른다고 합니다.** 확실히 못 맞춘 성분은 판정하지 않고 "검사 못함"으로 보여 줍니다. "규정에서 못 찾음"이 "안전함"은 아니라고 화면에 적습니다.

## 분석 말고 할 수 있는 것

| 화면 | 하는 일 | 알아 둘 것 |
|---|---|---|
| 비교 | 전성분표 두 개의 겹치는 성분, 한쪽에만 있는 성분, 규정에 걸린 성분 | LLM을 쓰지 않습니다. 확실히 식별 못 한 이름은 "한쪽에만 있다"고 하지 않습니다. 어느 쪽이 낫다는 판정은 없습니다 |
| 회수 조회 | 제품 이름으로 식약처 회수·판매중지 이력의 후보 찾기 | **공개 기간 안의 이력만**(2026-12-29 수집 29건). 이력이 없다는 것은 안전하다는 뜻이 아닙니다 |
| 물어보기 | 질문의 의도를 LLM(supervisor)이 골라 근거를 보여 주거나 해당 화면을 안내 | LLM이 답을 새로 쓰지 않습니다. 키가 없거나 한도에 닿으면 정확도가 낮은 낱말 규칙으로 나눕니다 |

제품 추천은 만들지 않았습니다(근거로 삼을 제품 데이터가 없습니다, [ADR-048](docs/DECISIONS.md)).

## 어떻게 동작하나

```mermaid
flowchart TD
    web["웹 앱<br/>텍스트·사진"] --> names
    mcp["Claude Desktop<br/>(MCP 서버)"] --> names

    names["① 이름 맞추기<br/>식약처 성분 사전"] --> rules["② 규정 검사<br/>고시 별표 1·2"]
    rules --> search["③ 근거 검색<br/>성분 지식 문서"]

    search -->|웹 앱| draft["④ 설명 작성<br/>LLM<br/>근거 id 필수"]
    draft --> verify["⑤ 검증<br/>규칙 검사 먼저<br/>LLM 판정 보조"]
    verify -.->|실패하면 다시 작성| draft
    verify --> report["리포트"]

    search -->|MCP, 키 없음| facts["판정과 근거만"]

    classDef llm fill:#e8ddff,stroke:#6b4fbb,color:#222
    class draft,verify llm
```

보라색이 LLM을 부르는 곳입니다(사진 입력은 ① 앞에서 비전 LLM이 글자를 읽습니다). Python 3.12, LangGraph, SQLite, ChromaDB, rapidfuzz, Streamlit, FastAPI, MCP. 자세한 구조는 [ARCHITECTURE.md](docs/ARCHITECTURE.md), 설계 결정과 버린 안은 [DECISIONS.md](docs/DECISIONS.md)에 있습니다.

## 어떻게 검증했나

- 튜닝은 dev에서만 하고 test 수치를 보고합니다. 목표치는 미리 고정했고 미달해도 낮추지 않았습니다.
- 지표·판정 규칙까지 코드 전에 사전 등록한 것은 일부(LLM judge, 알레르기)입니다.
- test를 딱 한 번만 연 것은 아닙니다. 정규화·규정·검색은 재실행 1회(값 동일)를 했고, push 전 회귀 게이트가 test 집계를 다시 계산합니다(튜닝에는 쓰지 않음).
- OCR 채택은 dev 결과를 본 뒤 사전 규칙의 예외로 정했습니다(test 전).
- 기록: [평가 요약](docs/EVALUATION.md) · [평가 히스토리](docs/PROGRESS.md#평가-히스토리) · [CI 게이트가 저하를 잡은 화면](docs/assets/05_gate_failure.md)

## 두 가지 사용 방식

| | 웹 앱 | MCP 서버 |
|---|---|---|
| 어디서 | [배포 링크](https://flipfact.streamlit.app) | 내 컴퓨터의 Claude Desktop 등 |
| 입력 | 텍스트, 사진, 알레르기·임신·수유 표시, 내 화장대 | 대화로 요청 |
| 설명 | FlipFact가 쓰고 검증 | 대화 중인 AI가 말함. **검증할 수 없음** |
| 유료 LLM 호출 | 서비스 쪽에서 (하루 한도와 비용 상한) | FlipFact 서버는 없음 |
| 비교·회수 조회 | 화면의 탭 | 도구 `compare_products`, `check_recall` |

MCP 서버의 도구는 6개입니다.

| 도구 | 하는 일 |
|---|---|
| `normalize_ingredients` | 성분 이름을 식약처 성분 사전에 맞춤 |
| `check_regulations` | 고시 별표 1·2의 금지·제한 검사 |
| `search_ingredient_knowledge` | 성분 지식 문서에서 근거 검색 |
| `check_routine` | 여러 제품을 함께 쓸 때의 주의사항 안내, 통념 확인, 반응 기록 분석 |
| `compare_products` | 전성분표 두 개 비교 |
| `check_recall` | 제품 이름으로 회수·판매중지 이력 후보 찾기 |

MCP에서는 AI가 질문을 넘겨주지 않으면 의료 안내가 붙지 않습니다. 연결 방법과 실제로 있었던 일은 [docs/MCP.md](docs/MCP.md)를 보세요.

## 한계

- **의료 진단이 아닙니다.** 피부 질환, 임신·수유, 약물 관련 판단은 전문가와 상의하세요.
- **식약처 고시 별표 1·2만 봅니다.** 다른 나라 규제는 보지 않습니다. 전성분표에는 함량이 없어 한도 준수는 판단하지 못합니다.
- **옛 이름과 영문 별칭에 약합니다.** 식약처 성분 사전에 없는 표기는 알레르기 표시에서 확정하지 못합니다.
- **평가셋이 작고 치우쳐 있습니다.** 한국어 제품의 81%가 한 그룹 계열 브랜드입니다. 브랜드 원문은 저장소에 없어 일부 수치는 밖에서 재현할 수 없습니다.
- **질문 의도 분류(라우터)의 평가 문장은 AI가 썼습니다.** test 문장도 AI가 작성해서 실제 사용자 질문에서의 성능은 알 수 없습니다(dev·test 모두).
- **의료 질문을 절반쯤 놓칩니다.** 낱말 검사라서 낱말 목록 밖의 표현은 걸리지 않습니다([ADR-050](docs/DECISIONS.md)).
- **회수 조회는 수집 시점의 자료입니다.** 실시간이 아니고 이름 문자열만 비교합니다. 매칭 test(미탐 0/60, 오탐 0/32)는 실제 이름 12개를 규칙으로 바꾼 것이라 실제 입력의 성능이 아닙니다.
- **사진 입력은 실제 카메라 사진으로 배포본에서 시연하지 않았습니다.** OCR 정답은 사람이 확인하지 않았습니다.
- **비용 보호는 완전하지 않습니다.** 화면당 한도는 새로고침으로 우회되고, 하루 카운터는 재시작하면 0이 됩니다.
- 공개 고시의 재배포 판단은 법률 자문이 아닙니다.

## 다음에 할 일

- 평가 입력과 독립된 출처의 **별칭 사전**으로 알레르기 미탐 줄이기
- LLM 분류를 함께 쓰는 의료 가드 보강(새 test 문장 필요)
- 전체 [로드맵](docs/ROADMAP.md)

## 로컬에서 실행

[uv](https://docs.astral.sh/uv/)가 필요합니다(Python 3.12는 uv가 받습니다).

```bash
git clone https://github.com/leejann-n/Flipfact.git
cd Flipfact
uv sync
cp .env.example .env
```

`.env`에서 다음 한 줄을 채웁니다. 시작할 때 데이터 묶음(약 69MB)을 받아 sha256으로 확인합니다.

```
FLIPFACT_BUNDLE_REPO=leejann-n/Flipfact
```

```bash
uv run python scripts/serve_local.py ui     # http://127.0.0.1:8501
```

- **첫 실행은 2분 가까이 걸릴 수 있습니다.** 임베딩 모델(약 470MB)도 처음에 받습니다. 새 클론에서 103초였습니다(2026-12-24, 1회).
- API 키 없이도 예시와 규정 판정이 동작합니다. `.env`에 `ANTHROPIC_API_KEY`를 넣으면 AI 설명과 사진 입력이 켜지고 **비용이 듭니다.**
- 테스트: `uv run pytest -q && uv run ruff check .` (새 클론 2026-12-24: 1,798개 통과, 5개 건너뜀)
- 원본 데이터에서 직접 만드는 절차는 [DATA_SOURCES.md](docs/DATA_SOURCES.md)에 있습니다(새 클론에서 끝까지 검증하지는 않았습니다).
- 인증서 오류 등 문제 해결: [DEVELOPMENT.md](docs/DEVELOPMENT.md)

## 라이선스와 출처

**데이터 기준일 2026-12-15** · 식품의약품안전처고시 제2026-19호(시행 2026-03-18) · 회수·판매중지 수집일 2026-12-29

- **코드**: [MIT](LICENSE) © 2026 leejann-n
- **데이터는 MIT가 아니며 각 출처의 조건을 따릅니다.** 자세한 범위는 [DATA_SOURCES.md](docs/DATA_SOURCES.md), 배포 번들의 `ATTRIBUTION.md`에 있습니다.

| 출처 | 조건 |
|---|---|
| 식품의약품안전처 화장품 원료성분정보·규제정보·회수·판매중지 정보 (공공데이터포털) | 이용허락범위 제한 없음. 출처와 데이터 기준일 표시 |
| 「화장품 안전기준 등에 관한 규정」 별표 1·2 (식품의약품안전처고시 제2026-19호, [국가법령정보센터](https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000276068)) | 저작권법 제7조상 보호받지 못하는 저작물이라는 개인 판단. 출처·고시 번호 표시 |
| [Open Beauty Facts](https://world.openbeautyfacts.org) 영문 전성분 7개 (평가셋) | ODbL 1.0 / DbCL 1.0. *Contains information from Open Beauty Facts, which is made available under the Open Database License.* 파생 데이터도 같은 조건으로 공유 |
| Open Beauty Facts 제품 사진 (OCR 평가용, 사진 파일은 저장소에 없고 원본 링크는 [`ocr_images.csv`](data/manifests/ocr_images.csv)) | CC BY-SA 3.0. 출처 링크 표시, 파생 정답·예측은 같은 조건으로 공유. 포장 디자인·상표 등 제3자 권리는 덮지 않음 |
| [`intfloat/multilingual-e5-small`](https://huggingface.co/intfloat/multilingual-e5-small) (임베딩 모델) | MIT. 실행할 때 내려받으며 저장소에 가중치는 없음 (Wang et al., arXiv:2402.05672) |

## English summary

- **FlipFact** analyzes a cosmetics ingredient list: deterministic rules (Korea MFDS notice, Annex 1 & 2) make the judgement, and an LLM only explains it with cited evidence.
- Test-set results: ingredient name matching 99.8% (631/632); prohibited/restricted recall 88.9% (16/18, target of 100% not met).
- Allergy flagging: 0/80 false alarms, 1/80 silent misses, but only 57.5% confirmed hits (target not met).
- Also: comparing two ingredient lists, a recall / sales-suspension lookup (only the 29 records still within their disclosure period when collected on 2026-12-29; no record does not mean safe), and a question box whose LLM router scored 99.4% on a 60-question test set (keyword rules: 75.0%). The test questions were also written by AI, so performance on real user questions is unknown.
- Two ways to use it: a [Streamlit web app](https://flipfact.streamlit.app) and an MCP server with 6 tools for Claude Desktop. The UI and docs are in Korean.
- Cost and latency of one AI-explained analysis: p50 6.8 s, p95 17.4 s, about $0.0015 (estimated from tokens; 45 runs on a development PC, not the deployed app). Rules-only: p50 0.04 s, free.
- Built with Python, LangGraph, SQLite, ChromaDB and FastAPI. Not medical advice.
