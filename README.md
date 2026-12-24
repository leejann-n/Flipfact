[![CI](https://github.com/leejann-n/Flipfact/actions/workflows/ci.yml/badge.svg)](https://github.com/leejann-n/Flipfact/actions/workflows/ci.yml)

![FlipFact 데모: 전성분표의 형광펜 성분을 누르면 카드가 뒤집혀 고시 번호·한도·출처가 보인다](docs/assets/07_ui_demo.gif)

# FlipFact

> **Flip it. Get the facts.** — 뒤집으면, 팩트가 보인다

화장품 전성분표를 넣으면, **식약처 고시 규칙이 판정하고 AI는 그 결과를 설명만** 하는 근거 기반 성분 분석 에이전트입니다. 리포트의 모든 문장에는 고시 조항이나 지식 문서의 출처가 붙고, 근거를 못 찾은 말은 출력하지 않습니다.

**배포 링크: [flipfact.streamlit.app](https://flipfact.streamlit.app)** (API 키 없는 모드: 규정 판정과 근거만, AI 설명 없음)  ·  데이터 기준일 2026-12-15 · 식약처고시 제2026-19호(시행 2026-03-18)

> 앱을 처음 열거나 한동안 쓰지 않아 잠들었다 깨면 데이터와 모델을 다시 불러와서 첫 화면까지 **30~40초** 걸립니다(Cloud 로그로 재부팅 1회를 쟀습니다). 화면의 "불러오는 중" 안내가 사라지면 쓸 수 있습니다. 앱이 잠들어 있다고 나오면 Streamlit이 보여 주는 깨우기 버튼을 누르세요.

## 핵심 숫자

모든 수치는 기준을 미리 정해두고 dev로 튜닝한 뒤, test 세트는 튜닝 없이 측정한 값입니다. 정규화·규정 검사·지식 검색은 첫 측정 뒤 재실행 1회(값 동일), 리포트·OCR은 1회 측정입니다. push 때마다 도는 회귀 게이트가 test 집계를 다시 계산하지만, 집계만 하고 튜닝에는 쓰지 않습니다(ADR-024).

| 무엇을 | 결과 | 규모와 주의 |
|---|---|---|
| 성분 이름 맞추기 (정규화: 정확 일치 → 퍼지 → 임베딩) | 정확도 **99.8%** (631/632) | 실제 제품 전성분에서 뽑은 632행 |
| 규정 검사 (별표 1·2, LLM 미사용) | 별표 항목 재현율 **61/61**, 제품 기준 엄격 **88.9%** (16/18), 느슨 94.4% (17/18) | 제품 기준은 18건이라 작다. 100% 기준은 **못 채웠다**(놓친 묶음은 PROGRESS에 있다) |
| 지식 검색 | 상위 1건 적중 **40/40**, 근거 없는 질문 기권 **8/8** | 질문 40개 + 기권 8개 |
| 리포트의 근거 연결 | 규정 근거 13개가 모두 문장에 인용됨(**13/13**). LLM 첫 초안 36개 문장 중 **7개**가 규칙 위반(결정적 검사 D8·D10) → 검증을 거친 최종본은 **0개** | 리포트 12건(LLM을 부른 9건의 첫 초안 36문장). 최종본 0은 검증 루프가 위반 문장을 다시 쓰게 하거나 지우는 구조라 기대되는 값이고, 안전망 없는 LLM의 위반율은 첫 초안의 7/36(19.4%)이다. LLM judge는 사람 판정과 일치도가 낮아(kappa −0.13) 지표로 쓰지 않았다 |
| 사진에서 성분 읽기 (OCR) | 실사진 F1 **0.977** (채택한 Haiku 비전) vs 0.599 (RapidOCR) | test 25장(실사진 13). 정답은 사람이 확인하지 않은 교차 라벨이다 |

**test 분할이 없는 수치** (위 문장의 대상이 아님): 고시 별표 파싱은 1,325항목 전체를 자동 이중 대조해 99.47% 일치(사람이 확인한 수치가 아님), 분석 1건 비용은 약 $0.001~0.003(하루 상한 $1.00, [ADR-036](docs/DECISIONS.md)).

테스트 1,400여 개(`uv run pytest -q`)와 push 전 회귀 게이트(test 집계가 기준선보다 나빠지면 push 거부)가 있습니다.

## 어떻게 동작하나

```
Streamlit UI ──(직접 호출 또는 HTTP)──> 분석 서비스 (하루·세션·비용 한도, 요청별 비용 기록)
                                              │
                                  LangGraph 분석 그래프
   guard → extract → normalize → check_rules → retrieve → draft_report → verify → finalize
   (한도)  (텍스트/   (성분명     (별표 1·2     (성분 지식   (LLM이 근거    (근거 id·내용  
           사진 OCR)   정규화)     판정, LLM 없음) 검색, RAG)  달린 문장 작성) 검사, 재시도)
                                              │
              SQLite (성분 마스터·별표 규칙)      ChromaDB (성분 지식 청크)
```

- **사실은 도구가, 설명은 LLM이.** 금지·제한 여부, 성분명 매칭, 수치는 결정적 코드가 정합니다. LLM은 그 결과를 문장으로 풀 뿐이고, `verify`가 모든 문장의 근거 id가 실제 근거에 있는지 검사합니다.
- **모르는 것은 모른다고 말합니다.** 이름을 확실히 못 맞춘 성분은 판정하지 않고 "검사 못함"과 후보 이름으로 보여 줍니다. 규정에 안 걸렸다는 것이 안전하다는 뜻이 아님도 화면에 적습니다.
- **웹 앱의 데이터는 번들로** 묶어(성분 마스터·별표 규칙·지식 문서·임베딩, 약 69MB) GitHub Release에 올리고, 시작할 때 받아 sha256으로 검증합니다.
- 설계 결정은 [`docs/DECISIONS.md`](docs/DECISIONS.md)(ADR-001~041), 구조는 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)에 있습니다.

## 실행 방법

```bash
uv sync                                       # Python 3.12 (uv가 관리)
cp .env.example .env                          # ANTHROPIC_API_KEY는 선택. 비우면 AI 설명 없이 규정 판정만 한다
uv run python scripts/serve_local.py ui       # http://127.0.0.1:8501 (주소를 127.0.0.1로 고정한다)
uv run pytest -q && uv run ruff check .
```

- **데이터 준비가 먼저 필요합니다.** 앱은 `data/processed/`(SQLite·Chroma)를 읽습니다. 두 가지 길이 있습니다.
  1. **배포 번들을 받는다(권장).** `.env`의 `FLIPFACT_BUNDLE_REPO`를 설정하면 시작할 때 받아서 해시로 검증합니다(Release 업로드 뒤 가능).
  2. **원본에서 직접 만든다.** 공공데이터포털 인증키(`DATA_GO_KR_SERVICE_KEY`)로 `scripts/fetch_data_go_kr.py`를 돌리고, 고시 별표 HWPX는 국가법령정보센터에서 받아 `data/raw/regulation/`에 두고, `scripts/build_db.py`와 `scripts/build_knowledge_index.py`를 차례로 실행합니다(원본 해시가 매니페스트와 다르면 중단). 절차는 [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md)에 있습니다.
  - 새 클론에서 이 순서가 끝까지 되는지는 **아직 검증하지 않았습니다**(U8에서 확인 후 이 문장을 지웁니다).
- 키 없이도 "예시 보기" 탭과 규정 판정은 동작합니다. 키를 넣으면 AI 설명과 사진 입력이 켜지고, 비용 한도가 적용됩니다.
- 로컬 서버는 항상 127.0.0.1로만 띄웁니다. 주소 없이 띄운 Streamlit은 외부 주소로도 열립니다.

## 한계

- **의료 진단이 아닙니다.** 피부 질환·임신·수유·약물 관련 판단은 일반 정보만 주고 전문가 상담을 안내합니다.
- **고시 별표 1·2만 봅니다.** 다른 규제(타국, 기능성 심사 등)와 배합 농도는 판단하지 못합니다. 함량을 전성분표로 알 수 없어 한도 준수 여부는 판정하지 않고, 조건이 붙은 금지 성분은 "조건부"로만 표시합니다.
- **고시 재배포 판단은 법률 자문이 아닙니다.** 상업적 이용 전에 다시 확인해야 합니다.
- 평가셋은 작습니다(규정 검사 제품 18건, 지식 검색 40문항, 사진 25장). OCR 정답은 사람이 확인하지 않았고, 한국어 사진 정답은 일부만 남았습니다.
- 비용 보호의 세션 한도는 새로고침으로 우회되고, 하루 카운터는 서버 재시작 때 0으로 돌아갑니다. 마지막 방어선은 콘솔의 월 지출 한도입니다.
- 지금 만든 것은 성분 분석 에이전트, 개인화(알레르기·화장대), [MCP 서버](docs/MCP.md)입니다. 제품 비교·추천은 아직 만들지 않았습니다([로드맵](docs/ROADMAP.md)).
- 무료 호스팅은 12시간 접속이 없으면 잠들고, 깨울 때 데이터와 모델을 불러오느라 1분쯤 걸립니다.

## 라이선스

- **코드**: [MIT](LICENSE) © 2026 leejann-n
- **데이터는 MIT가 아니며, 각 출처의 라이선스를 따릅니다.** 출처별 조건과 이 저장소·번들에 들어 있는 범위는 [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md)에 있습니다. 배포 번들에도 같은 취지의 `ATTRIBUTION.md`가 들어 있습니다.

| 출처 | 조건 |
|---|---|
| 식품의약품안전처 화장품 원료성분정보·규제정보 (공공데이터포털) | 이용허락범위 제한 없음. 출처와 데이터 기준일(2026-12-15) 표시 |
| 「화장품 안전기준 등에 관한 규정」 별표 1·2 (식품의약품안전처고시 제2026-19호, 시행 2026-03-18, [국가법령정보센터](https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000276068)) | 저작권법 제7조상 보호받지 못하는 저작물이라는 개인 판단. 출처·고시 번호 표시 |
| [Open Beauty Facts](https://world.openbeautyfacts.org) 영문 전성분 7개 (평가셋) | ODbL 1.0 / DbCL 1.0. *Contains information from Open Beauty Facts, which is made available under the Open Database License.* 파생 데이터도 같은 조건으로 공유 |
| Open Beauty Facts 제품 사진 (OCR 평가용, 사진 파일은 저장소에 없고 원본 링크는 [`data/manifests/ocr_images.csv`](data/manifests/ocr_images.csv)) | CC BY-SA 3.0. 출처 링크 표시, 파생 정답·예측은 같은 조건으로 공유. 포장 디자인·상표 등 제3자 권리는 덮지 않음 |
| [`intfloat/multilingual-e5-small`](https://huggingface.co/intfloat/multilingual-e5-small) (임베딩 모델) | MIT. 실행할 때 내려받으며 저장소에 가중치는 없음 (Wang et al., arXiv:2402.05672) |

---

## 개발자 노트

- Claude Code로 작업하는 방법(`/phase`, `/wrap` 등): [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md)

### 개발 환경 문제 해결

#### uv가 다운로드 중 `invalid peer certificate: UnknownIssuer`로 실패한다

- **증상:** `uv python install 3.12`, `uv sync` 등에서 `client error (Connect)`, `invalid peer certificate: UnknownIssuer`가 난다.
- **원인:** 백신이나 회사·학교 네트워크가 HTTPS 통신을 중간에서 가로채며 자체 인증서를 끼워 넣는 환경이다. uv는 기본으로 내장 인증서 목록을 쓰는데 그 목록에 이 인증서가 없어서 연결을 거부한다.
- **해결:** Windows 인증서 저장소를 쓰도록 한다. 한 번만 쓰려면 `--system-certs` 플래그를 붙인다.
  ```powershell
  uv python install 3.12 --system-certs
  uv sync --system-certs
  ```
  매번 붙이기 번거로우면 사용자 환경 변수로 등록한다. (`uv sync --help`의 `[env: UV_SYSTEM_CERTS=]`로 확인한 이름이다. 등록 후에는 터미널을 새로 열어야 적용된다.)
  ```powershell
  [Environment]::SetEnvironmentVariable('UV_SYSTEM_CERTS', '1', 'User')
  ```
- **주의:** `--allow-insecure-host` 등으로 인증서 검증을 끄지 않는다. 내려받는 파일의 무결성 검증을 포기하는 것이다.
- 예전 플래그 `--native-tls`는 deprecated이므로 `--system-certs`를 쓴다.

### 파일 인코딩 규칙

- 모든 텍스트 파일은 **BOM 없는 UTF-8, 줄바꿈 LF**다. (`.editorconfig`, `.gitattributes`)
- **예외 1개**: `data/eval/regulation_parse/*.csv`(별표 파싱 대조 시트)는 **BOM이 있는 UTF-8(utf-8-sig)** 이다.
  사람이 엑셀로 열어 판정을 적는 파일이라, BOM이 없으면 엑셀에서 한글이 깨진다.
  엑셀에서 저장할 때는 "CSV UTF-8(쉼표로 분리)"를 고른다.
- 코드로 이 시트를 읽을 때는 `encoding="utf-8-sig"`를 쓴다.
