"""환경 설정.

`.env`와 환경변수를 타입이 있는 `Settings` 객체로 읽는다.
값이 잘못되면(예: 모르는 LLM provider) 실행 시작 시점에 바로 에러가 난다.
비밀 키는 `SecretStr`이라 repr·로그에 노출되지 않는다.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProviderName = Literal["anthropic", "openai"]

# LLM 모델은 여기서 정한다. `.env`의 LLM_MODEL·LLM_JUDGE_MODEL은 이 기본값을 덮어쓰는 용도이며,
# 아래 목록에 없는 모델(큰 모델)은 어떤 경로든 명시적 승인(confirm_large_model)이 있어야 쓰인다.
DEV_LLM_MODEL = "claude-haiku-5-5"  # 개발 중 기본: 작은 모델로 먼저 확인한다
LLM_MODELS_WITHOUT_CONFIRMATION = frozenset({DEV_LLM_MODEL})

# 원본 데이터 위치 (프로젝트 루트에서 실행한다고 가정한다)
RAW_DATA_DIR = Path("data/raw")

# 공공데이터포털 API
DATA_GO_KR_MAX_PAGE_SIZE = 500  # 서비스가 허용하는 한 페이지 최대 건수 (501을 보내면 에러)
DATA_GO_KR_MAX_RETRIES = 3
DATA_GO_KR_BACKOFF_SECONDS = 1.0  # 재시도 대기: 1초, 2초, 4초 ...
DATA_GO_KR_TIMEOUT_SECONDS = 30.0

# 가공 파이프라인 경로 (프로젝트 루트 기준)
MANIFEST_PATH = Path("data/manifests/raw_manifest.csv")
DB_PATH = Path("data/processed/flipfact.sqlite")
# 회수 이력은 성분·규정 DB보다 자주 갱신해서 파일을 나눈다 (Phase 09)
RECALL_DB_PATH = Path("data/processed/recalls.sqlite")
# 품목명 후보로 보이는 최소 점수(0~100). dev에서 고른다 (ADR-049)
RECALL_MATCH_THRESHOLD = 90.0
# 고정 목표 (ADR-049). 결과를 본 뒤에 바꾸지 않는다
RECALL_MAX_FALSE_ALARM_RATE = 0.05
RECALL_MAX_MISS_RATE = 0.10
RECALL_THRESHOLD_GRID = tuple(float(t) for t in range(70, 101))
RECALL_EVAL_SEED = 20261229
RECALL_CASES_PATH = Path("data/eval/local/recall_cases.jsonl")  # gitignore, 해시만 커밋
RECALL_CASES_HASH_PATH = Path("data/manifests/recall_eval.sha256")
RECALL_TEST_RUNS_PATH = Path("data/eval/recall_test_runs.csv")

# 라우터 평가 (ADR-002). dev·test 문장은 서로 다른 AI 에이전트가 썼다
ROUTER_DEV_PATH = Path("data/eval/dev/router_cases.jsonl")
ROUTER_TEST_PATH = Path("data/eval/test/router_cases.jsonl")
ROUTER_NEAR_DUPLICATE_RATIO = 85.0  # test 문장이 dev 문장과 이만큼 비슷하면 다시 쓴다
ROUTER_GUARD_DEV_PATH = Path("data/eval/dev/guard_cases.jsonl")
ROUTER_GUARD_TEST_PATH = Path("data/eval/test/guard_cases.jsonl")
GUARD_TEST_RUNS_PATH = Path("data/eval/guard_test_runs.csv")  # test 1회 실행 기록 (건수만)
ROUTER_FOLLOWUP_DEV_PATH = Path("data/eval/dev/followup_cases.jsonl")
ROUTER_FOLLOWUP_TEST_PATH = Path("data/eval/test/followup_cases.jsonl")
ROUTER_RUNS_PATH = Path("data/eval/router_runs.csv")  # 튜닝 회차·비용·test 실행 기록 (커밋)
ROUTER_TEST_SUMMARY_PATH = Path("data/eval/router_test_summary.json")  # 안별 수치, 문장 없음
ROUTER_MAX_TUNING_ROUNDS = 3  # 안마다. 0회차(처음 작성한 것)는 세지 않는다
ROUTER_CHECK_MAX_USD = 0.05  # 연결 확인 한 번의 상한
ROUTER_DEV_MAX_USD = 1.00  # 연결 확인과 dev 튜닝을 합친 누적 상한
ROUTER_TEST_MAX_USD = 1.50
ROUTER_TEST_REPEATS = 3  # LLM을 쓰는 안의 test 반복 횟수
# dry-run 가정. 출력 토큰(생각 포함)은 재 본 적이 없어 두 값으로 보인다
ROUTER_ASSUMED_OUTPUT_TOKENS = (300, 1000)
# 도구를 주면 붙는 시스템 프롬프트 토큰 (Haiku 5.5, tool use overview 문서 2026-12-29 확인)
TOOL_USE_SYSTEM_TOKENS = 286

# 별표 파싱 정확도(regulation_parse) 표본: 시드는 표본을 보기 전에 정해 고정한다. 바꾸지 않는다.
REGULATION_PARSE_SEED = 7312
REGULATION_PARSE_ANNEX1_SIZE = 50
REGULATION_PARSE_ANNEX2_SIZE = 50  # 분류별 항목 수에 비례해 층화 추출
REGULATION_PARSE_DIR = Path("data/eval/regulation_parse")

# 별표 PDF 추출기: 표 위쪽 좌표가 그 PDF의 최빈값에서 이 값(pt) 안이면 이어지는 표로 본다
PDF_TABLE_TOP_TOLERANCE_PT = 2.0

# 이중 대조 사람 확인 표본 (ADR-007): 시드는 표본을 뽑기 전에 정해 고정한다. 바꾸지 않는다.
REGULATION_REVIEW_SEED = 4417
REGULATION_REVIEW_AGREED_PER_ANNEX = 15  # 두 추출기가 일치한 항목 중 별표마다 뽑는 수
REGULATION_REVIEW_BOUNDARY_SIZE = 5  # 쪽 경계 규칙으로 일치 처리한 항목 중 규칙 검증용으로 뽑는 수

# 판정 근거 이미지 (ADR-007): PDF 쪽을 그려서 항목 부분을 잘라 보관한다.
EVIDENCE_IMAGE_DPI = 130
EVIDENCE_MARGIN_PT = 3.0
EVIDENCE_NAME_PREFIX_LENGTH = 4  # 원료명 앞 몇 글자로 행을 찾는가

# 별표 <-> API 교차 대조의 어긋남 원인 분류 표본 (U8): 시드는 표본을 뽑기 전에 고정한다.
# 개발용 표본(시드 5821)은 이름 비교 규칙의 결함을 찾는 데만 썼다. 보고하는 원인 분포는
# 규칙을 고정한 뒤 새 시드로 뽑은 표본에서만 낸다. (dev/test 분리와 같은 원칙)
REGULATION_XCHECK_DEV_SEED = 5821
REGULATION_XCHECK_SEED = 9047
REGULATION_XCHECK_SAMPLE_SIZE = 40  # 방향마다 뽑는 수
REGULATION_XCHECK_DIR = Path("data/eval/regulation_xcheck")
REGULATION_LINK_DIR = Path("data/eval/regulation_link")  # U9 규정 항목 <-> 마스터 연결

# 성분 ID: "ing_" + 정제한 한글 표준명 sha256의 앞 N자리 (16진수)
INGREDIENT_ID_HEX_LENGTH = 12


# OCR 비교 (Phase 06)
OCR_GOLD_ANTHROPIC_MODEL = "claude-sonnet-5-5"
OCR_GOLD_OPENAI_MODEL = "gpt-5.4-mini"
OCR_OPENAI_REASONING_EFFORT = "medium"  # 모델 기본값
OCR_PHOTO_PROMPT = "ocr_transcribe_v1"  # 에이전트의 사진 입력이 쓰는 프롬프트 (채택 b, ADR-033)
OCR_VISION_MAX_EDGE_PX = 2576  # Claude 고해상도 등급의 긴 변 상한
# 원본 크기(4254px)로 보내면 선명한 사진에서도 목록을 지어냈다(ADR-031). 2576px에서는 정확히 읽었다
OCR_OPENAI_MAX_EDGE_PX = 2576
OCR_JPEG_QUALITY = 95
OCR_MAX_OUTPUT_TOKENS = 8192  # 생각 토큰도 여기에 포함된다
OCR_TYPICAL_OUTPUT_TOKENS = 900  # 추정(dry-run용). 실제 사용량은 호출 뒤에 기록한다
OCR_TYPICAL_TEXT_TOKENS = 1500  # 후처리에 넣는 OCR 글 길이 추정
OCR_WORST_TEXT_TOKENS = 6000
OCR_RAPIDOCR_LANG = "korean"  # PP-OCRv5 한국어 모델은 영문도 읽는다
OCR_RAPIDOCR_USE_CLS = True  # 180도 방향 분류기(라이브러리 기본값). 켬·끔은 dev에서 비교한다


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # `.env.example`처럼 `KEY=`로 비워 둔 값은 설정하지 않은 것(기본값)으로 본다.
        env_ignore_empty=True,
        extra="ignore",
    )

    # LLM (모델명은 코드가 아니라 .env에서 주입한다)
    llm_provider: LLMProviderName = "anthropic"
    llm_model: str = DEV_LLM_MODEL
    llm_judge_model: str = DEV_LLM_MODEL
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_vision_model: str = OCR_GOLD_OPENAI_MODEL  # OCR 정답 초안 전용 (ADR-028)

    # 임베딩 (provider 종류와 모델은 Phase 02에서 정한다)
    embedding_provider: str = "openai"
    embedding_model: str | None = None

    # 공공데이터포털
    data_go_kr_service_key: SecretStr | None = None

    # 관측성: 로컬 평가에서만 쓴다 (ADR-054). 비우면 아무것도 보내지 않는다.
    # 여기 값은 환경 변수로 내보내지 않으므로 SDK가 스스로 켜지지 않는다
    langsmith_api_key: SecretStr | None = None
    langsmith_endpoint: str | None = None  # EU 계정만 필요하다

    # 배포 번들 (ADR-035). 저장소를 가리키면 시작할 때 Release에서 받아 검증한다.
    # 비우면 로컬 데이터를 쓴다.
    # 공개 저장소는 토큰이 필요 없다. 비공개 저장소만 읽기 전용 토큰을 배포 secrets에 둔다.
    bundle_repo: str | None = Field(default=None, validation_alias="FLIPFACT_BUNDLE_REPO")
    bundle_token: SecretStr | None = Field(default=None, validation_alias="FLIPFACT_BUNDLE_TOKEN")

    # 값이 있으면 UI가 서비스를 직접 부르는 대신 HTTP로 API를 부른다(로컬 end-to-end). 비우면 직접.
    api_url: str | None = Field(default=None, validation_alias="FLIPFACT_API_URL")

    # 요청별 비용 기록 파일. 비우면 기본 경로, "off"면 파일 기록을 끈다(표준 출력 기록은 남는다)
    cost_ledger: str | None = Field(default=None, validation_alias="FLIPFACT_COST_LEDGER")

    # MCP 서버 시작 때 데이터·모델을 미리 불러올지. 끄면 첫 도구 호출이 기다린다 (ADR-046)
    mcp_preload: bool = Field(default=True, validation_alias="FLIPFACT_MCP_PRELOAD")

    # 경로
    sqlite_path: Path = Path("data/processed/flipfact.db")
    chroma_dir: Path = Path("data/processed/chroma")


@lru_cache
def get_settings() -> Settings:
    """프로세스 안에서 한 번만 읽은 설정을 돌려준다. 테스트에서는 `cache_clear()`로 비운다."""
    return Settings()


# 웹 페이지 수집(제품 전성분 텍스트): 서버 부담을 줄이기 위한 요청 간격과 제한
WEB_USER_AGENT = "flipfact-research/0.1"
WEB_REQUEST_INTERVAL_SECONDS = 1.0
WEB_TIMEOUT_SECONDS = 30.0
PRODUCTS_RAW_DIR = RAW_DATA_DIR / "products"

# 정규화 평가셋 dev/test 분할(성분표 단위, 언어·브랜드 층화). 시드는 결과를 보기 전에 고정한다.
NORMALIZE_SPLIT_SEED = 20261216
NORMALIZE_TEST_FRACTION = 0.4  # dev:test = 6:4

# 알레르기 평가셋 (ADR-044). 시드는 정규화 평가·스트레스와 다르다.
ALLERGY_SPLIT_SEED = 20261224
ALLERGY_TEST_FRACTION = 0.4  # dev:test = 6:4
ALLERGY_GROUP_NAMES = ("향료",)  # 성분 하나가 아니라 군을 가리키는 이름은 평가 범위 밖이다
ALLERGY_CASE_SEED = 20261225  # 사례 생성 시드. 정규화 스트레스(ADR-008)와 다르다
NORMALIZE_EVAL_DIR = Path("data/eval")
PRODUCT_REVIEW_PATH = Path("data/manual/product_review.csv")

# test 라벨 사람 확인 큐에서 tier A 무작위 30묶음을 뽑는 시드: 큐를 만들기 전에 정해 고정한다.
NORMALIZE_REVIEW_SEED = 4108
NORMALIZE_REVIEW_RANDOM_A = 30

# 합성 스트레스 테스트 (ADR-008): 마스터 성분명을 규칙으로 변형해 만든다. 정답은 변형 전 성분이다.
# dev용과 test용은 시드와 원본 성분 집합을 나눈다. test용은 임계값 튜닝에 쓰지 않는다.
STRESS_DEV_SEED = 31415
STRESS_TEST_SEED = 27182
STRESS_PER_TYPE = 100  # 변형 유형마다 만드는 건수 (dev, test 각각)
STRESS_DEV_BASE_FRACTION = 0.6  # 마스터 성분의 60%는 dev 원본, 40%는 test 원본 (id 해시로 고정)
STRESS_MIN_KEY_LENGTH = 3  # 정규화 키가 이보다 짧은 성분은 변형 원본으로 쓰지 않는다
STRESS_DIR = Path("data/eval/stress")

# 정규화 평가 결과 (gitignore). test 실행 기록(`NORMALIZE_TEST_RUNS_PATH`)만 커밋한다.
NORMALIZE_RESULTS_DIR = Path("data/eval/results")
NORMALIZE_TEST_RUNS_PATH = Path("data/eval/test_runs.csv")

# Stage 2 fuzzy (ADR-009): 점수 방식과 임계값은 dev(실제 dev 잔여 + 합성 스트레스 dev)로만 정한다.
# 아래 값은 scripts/tune_fuzzy.py의 dev 결과로 채우며, test나 스트레스 test는 보지 않았다.
FUZZY_SCORER = "ratio_jamo"
FUZZY_THRESHOLD = 82.0  # 0~100. 이 점수 미만은 매칭하지 않는다 (dev F1 최대, ADR-009)
FUZZY_MIN_KEY_LENGTH = (
    3  # 키가 이보다 짧으면 퍼지 매칭을 하지 않는다 (짧은 키는 한 글자 차이가 너무 크다)
)
FUZZY_MARGIN = 3.0  # 1등과 다른 성분 2등의 점수 차가 이보다 작으면 불확실로 표시
FUZZY_UNCERTAIN_BAND = 4.0  # 임계값 + 이 값보다 낮은 점수는 불확실로 표시

# Stage 3 embedding (ADR-010): 후보 모델은 dev로 비교하고, 고른 모델·임계값은 아래에 고정한다.
# 모델은 모두 로컬에서 도는 다국어 문장 임베딩이다. 생성형 LLM은 쓰지 않는다.
EMBEDDING_MODELS: dict[str, dict[str, str]] = {
    "paraphrase-multilingual-MiniLM-L12-v2": {
        "hf_name": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "query_prefix": "",
        "passage_prefix": "",
    },
    "multilingual-e5-small": {
        "hf_name": "intfloat/multilingual-e5-small",
        "query_prefix": "query: ",
        "passage_prefix": "passage: ",
    },
    "bge-m3": {"hf_name": "BAAI/bge-m3", "query_prefix": "", "passage_prefix": ""},
}
EMBEDDING_MODEL = "multilingual-e5-small"  # dev 비교로 확정 (ADR-010)
EMBEDDING_THRESHOLD = 0.92  # 코사인 유사도. 이 미만은 매칭하지 않는다 (dev F1 최대, ADR-010)
EMBEDDING_MARGIN = 0.02  # 1등과 다른 성분 2등의 차가 이보다 작으면 불확실
EMBEDDING_UNCERTAIN_BAND = 0.03  # 임계값 + 이 값보다 낮은 점수는 불확실
EMBEDDING_BATCH_SIZE = 64
EMBEDDING_CACHE_DIR = Path("data/processed/embeddings")  # gitignore (data/processed)

# 규정 검사(Phase 03): 별표 이름 색인. 이름 전체가 아닌 별칭·예시·군 어간은 짧으면 우연히 겹치기
# 쉬워 이 길이 이상일 때만 키로 쓴다. 이름 전체 키는 제외(`납`은 한 글자).
RULE_ALIAS_MIN_KEY_LENGTH = 3

# 계열명 표: 원문이 성분 하나가 아니라 계열을 가리킬 때(예: rose ketones) 별표 규칙들에 연결한다.
FAMILIES_PATH = Path("data/manual/ingredient_families.csv")
FAMILY_MIN_SERIES_SIZE = 3  # 번호가 붙은 이름이 이만큼 모이면 계열 후보로 본다

# rules 평가셋 (ADR-014). (a) 별표 항목 무작위 추출: 시드는 추출 전에 정해 커밋한다.
RULES_EVAL_SEED = 20261217
RULES_ANNEX_CASES_PER_ANNEX = 40  # 별표 1·2 각 40건 (모두 합쳐 80건)
RULES_TEST_FRACTION = 0.4  # dev:test = 6:4
RULES_ANNEX_CASES_FILE = "rules_annex_cases.jsonl"  # data/eval/dev|test/ 아래
RULES_PRODUCT_CASES_FILE = "rules_product_cases.jsonl"  # (b) 제품 라벨, A5

# rules 평가셋 (b) 실제 제품 30개 (ADR-014): 정규화 평가의 제품 dev/test 분할을 따른다.
# 시드와 언어별 개수는 제품을 고르기 전에 정해 커밋한다. 성분 내용은 선택에 쓰지 않는다.
RULES_PRODUCT_SEED = 20261218
RULES_PRODUCT_QUOTA = {"dev": {"ko": 15, "en": 3}, "test": {"ko": 10, "en": 2}}  # 합 30
RULES_PRODUCT_LIST_FILE = "rules_products.txt"  # data/eval/dev|test/ 아래 (제품 ID만)
RULES_PRODUCT_LABELS_PATH = Path("data/eval/rules_product_labels.csv")  # 원문 없음, 커밋
RULES_PRODUCT_SHEET_DIR = Path("data/eval/local")  # 확인용 시트(원문 포함, gitignore)
FAMILY_USER_DECISIONS_PATH = Path(
    "data/manual/family_user_decisions.csv"
)  # 판단불가 후보의 사람 결정

# 지식 문서 (ADR-013)
KNOWLEDGE_DIR = Path("data/raw/knowledge")
# 섹션 이름 -> 설명. 공식 출처가 없는 섹션(function, skin_fit)은 비워 둘 수 있다.
KNOWLEDGE_SECTIONS: dict[str, str] = {
    "definition": "기원·정의",
    "regulation": "사용기준",
    "caution": "주의사항",
    "function": "기능(배합목적)",
    "skin_fit": "적합 피부",
}
KNOWLEDGE_MAX_INGREDIENTS = 50
KNOWLEDGE_SELECTION_PATH = Path("data/manual/knowledge_ingredients.csv")
KNOWLEDGE_FREQUENT_COUNT = 30  # dev 제품 빈도 상위에서 고르는 성분 수
KNOWLEDGE_MIN_DEV_PRODUCTS = 2  # 빈도 기준에 필요한 최소 dev 제품 수
GENERIC_DEFINITION_CUE = "다음의 구조를 갖는"  # 이 문구뿐인 정의는 정보가 거의 없다
KNOWLEDGE_API_URL = "https://www.data.go.kr/data/15111774/openapi.do"
KNOWLEDGE_API_TITLE = "공공데이터포털 원료성분정보 (식품의약품안전처, 15111774)"
KNOWLEDGE_NOTICE_URL = "https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000276068"
KNOWLEDGE_REVIEW_SEED = 20261219
KNOWLEDGE_REVIEW_SIZE = 30
KNOWLEDGE_REVIEW_PATH = Path("data/eval/knowledge_review.csv")

# RAG 인덱스 (K6)
CHROMA_DIR = Path("data/processed/chroma")  # gitignore (data/processed)
CHROMA_COLLECTION = "flipfact_knowledge"
RETRIEVAL_TOP_K = 3

# 검색 평가 (K8)
RETRIEVAL_EVAL_SEED = 20261220
RETRIEVAL_DEV_FRACTION = 0.6  # 성분 단위로 dev:test = 6:4
RETRIEVAL_GOLD_SIZE = 50
RETRIEVAL_GOLD_FILE = "retrieval_gold.jsonl"
RETRIEVAL_TEST_RUNS_PATH = Path("data/eval/retrieval_test_runs.csv")
RETRIEVAL_EVAL_KS = (1, 3, 5)  # 성공 지표는 Recall@5 (EVAL_PLAN)
RULES_TEST_RUNS_PATH = Path("data/eval/rules_test_runs.csv")
RETRIEVAL_GOLD_EXTRA_FILE = (
    "retrieval_gold_extra.jsonl"  # 바꿔 말한 문항과 기권 문항 (ADR-017 보강)
)
RETRIEVAL_ABSTAIN_SIZE = 20  # 기권 문항 수(dev 12 / test 8)


# --- Phase 04: 분석 에이전트와 LLM 비용 ---
# 모델별 단가(USD / 100만 토큰). 출처: https://platform.claude.com/docs/en/about-claude/pricing
# (2026-12-16 조회). 단가를 모르는 모델은 호출을 거부한다(추측하지 않는다). 가격이 바뀌면 고친다.
# Haiku 5.5는 프롬프트가 100,000토큰을 넘으면 더 비싼 단가를 쓴다.
LLM_PRICES_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing (2026-12-16)"
LLM_PRICES_USD_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-haiku-5-5": {
        "input": 0.10,
        "output": 0.50,
        "long_input": 0.50,
        "long_output": 2.50,
        "long_threshold": 100_000,
    },
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0},
    # OpenAI (developers.openai.com/api/docs/pricing, 2026-12-17, 입력 272k 토큰 이하 요금)
    "gpt-6.3-astra": {"input": 8.0, "output": 40.0},
    "gpt-6.2-sol": {"input": 2.0, "output": 10.0},
    "gpt-6.1-terra": {"input": 1.0, "output": 5.0},
    "gpt-6-luna": {"input": 0.1, "output": 0.5},
    "gpt-5.6-luna": {"input": 0.2, "output": 1.2},
    "gpt-5.4-mini": {"input": 0.75, "output": 4.5},
    "fake": {"input": 0.0, "output": 0.0},  # 테스트용 FakeLLM
}
LLM_DEFAULT_MAX_COST_USD = 1.0  # 한 번 실행의 비용 상한
LLM_CALL_LOG_PATH = Path("data/processed/llm_calls.jsonl")  # gitignore (data/processed/*)
DRAFT_MAX_OUTPUT_TOKENS = 6000  # 생각 토큰을 포함한 출력 상한
VERIFY_MAX_OUTPUT_TOKENS = 3000
AGENT_MAX_RETRIES = 2  # verify 실패 뒤 draft 재시도 횟수
GUARD_LOG_PATH = Path("data/processed/guard_log.jsonl")  # 의료 가드 발동 로그 (gitignore)
VERIFY_LOG_PATH = Path(
    "data/processed/verify_log.jsonl"
)  # verify 문제 목록·재시도 사유 (gitignore)

# judge 신뢰도 측정 규약 (ADR-023). 사람 채점 전에 고정한 값이라 결과를 보고 바꾸지 않는다.
JUDGE_KAPPA_MIN = 0.6  # "지표"로 쓸 kappa 점추정 하한
JUDGE_KAPPA_LOWER_MIN = 0.4  # "지표"로 쓸 95% 구간 하한의 하한
JUDGE_BOOTSTRAP_RESAMPLES = 10_000
JUDGE_BOOTSTRAP_SEED = 20261218
# 1단계 30건 먼저, 애매하면 2단계 20건 추가 (ADR-023). 층별 수:
JUDGE_STRATA_STAGE_1 = {"possible_or_conditional": 12, "confirmed": 9, "knowledge": 9}
JUDGE_STRATA_STAGE_2 = {"possible_or_conditional": 8, "confirmed": 6, "knowledge": 6}
JUDGE_MAX_CLAIMS_PER_CASE = 3  # 한 케이스에서 표본에 넣는 문장 수 상한(문장 간 독립성 완화)
JUDGE_CONSISTENCY_REPEATS = 5  # 같은 입력을 몇 번 판정시켜 일관성을 보나

# 리포트 평가셋 (ADR-025). 레시피 시드는 생성 전에 정해 커밋한다.
REPORT_EVAL_SEED = 20261219
REPORT_CASES_FILE = "report_cases.jsonl"  # data/eval/dev|test/ 아래
REPORT_SPLIT_PATH = Path("data/eval/report_split.json")  # 시드, 분할 ID 목록, 유형별 건수
REPORT_RECIPE_REJECTS_PATH = Path("data/eval/report_recipe_rejects.csv")  # 선언과 달라 버린 토큰
REPORT_TEST_FRACTION = 0.4  # dev:test = 6:4

# report suite (ADR-025). dry-run 추정의 "일반" 출력 크기(추정). 최악치는 max_output_tokens로.
TYPICAL_DRAFT_OUTPUT_TOKENS = 1500
TYPICAL_VERIFY_OUTPUT_TOKENS = 600
EVAL_RESULTS_DIR = Path("data/eval/results")  # gitignore
REPORT_TEST_RUNS_PATH = Path("data/eval/report_test_runs.csv")  # test 1회 실행 기록(커밋)

# judge 실행 (ADR-023). dry-run 추정의 판정 1건당 출력 크기(추정).
TYPICAL_VERDICT_OUTPUT_TOKENS = 150
JUDGE_CONSISTENCY_MAX_ITEMS = 30  # 일관성 측정에 쓰는 문장 수 (케이스 단위로 뽑는다)
JUDGE_SEED = 20261220  # 오류 주입·일관성 표본 시드
JUDGE_SAMPLE_PATH = Path("data/eval/test/judge_sample.jsonl")  # 채점 대기열 (커밋)
JUDGE_LABELS_PATH = Path("data/eval/test/judge_labels.csv")  # 사람 라벨 (커밋)

# 회귀 게이트 (ADR-024). 기준선보다 이 폭을 넘게 떨어지면 실패한다.
BASELINE_PATH = Path("data/eval/baseline.json")
GATE_RUNS_PATH = EVAL_RESULTS_DIR / "gate_runs.csv"  # gitignore: 게이트 실행 로그
GATE_MAX_DROP = {
    "normalize": 0.01,
    "rules": 0.0,
    "retrieval": 0.03,
    "report_fixture": 0.0,
    "allergy": 0.0,  # 하락 허용 없음(ADR-044 결정 11)
}


# --- Phase 06: OCR (ADR-028) ---
# 시드는 후보 데이터를 보기 전에 정해 고정한다. 바꾸지 않는다.
OCR_SELECT_SEED = 6021  # 후보 사진의 순서
OCR_SPLIT_SEED = 6022  # dev/test 분할
OCR_BRAND_CAP = 2  # 같은 브랜드 사진 상한
OCR_MIN_LONG_EDGE_PX = 500
OCR_MIN_REFERENCE_ITEMS = 5  # 참고 성분 텍스트를 쉼표로 나눈 최소 개수
OBF_EXPORT_URL = "https://static.openbeautyfacts.org/data/openbeautyfacts-products.jsonl.gz"
OCR_RAW_DIR = RAW_DATA_DIR / "obf"  # 내보내기 파일과 사진 (gitignore)
OCR_SOURCES_MANIFEST_PATH = Path("data/manifests/ocr_sources.csv")
OCR_QUOTA = {"ko": 12, "latin": 18}  # 실제 사진 층별 장수 (ADR-028 변경)
OCR_DEV_COUNT = {"ko": 6, "latin": 11}
OCR_IMAGE_DIR = OCR_RAW_DIR / "images"  # 실제 사진 (gitignore)
OCR_SCREENING_PATH = Path("data/manual/ocr_screening.csv")
OCR_IMAGES_MANIFEST_PATH = Path("data/manifests/ocr_images.csv")
OCR_SYNTH_COUNT = {"dev": 18, "test": 12}
OCR_SYNTH_SEED = 6023
OCR_SYNTH_WIDTH = 1100  # px
OCR_SYNTH_MARGIN = 40
OCR_SYNTH_FONT_SIZE = 22  # 실제 라벨의 작은 글씨를 흉내낸다
OCR_SYNTH_FONT_PATH = Path("C:/Windows/Fonts/NotoSansKR-VF.ttf")  # SIL OFL. 다른 OS는 --font
OCR_SYNTH_BLUR_RADIUS = (0.8, 1.4)
OCR_SYNTH_TILT_DEGREES = (3.0, 8.0)
OCR_SYNTH_GLARE_SIZE = 0.18  # 이미지 너비·높이에 대한 반지름 비율
OCR_SYNTH_DIR = Path("data/processed/ocr_synthetic")  # gitignore
OCR_ESTIMATE_TOLERANCE_TOKENS = 500  # 이만큼 넘게, 그리고 30% 넘게 빗나가면 남은 호출을 멈춘다
OCR_ESTIMATE_TOLERANCE_RATIO = 0.3
OCR_LOCATE_MIN_SCORE = 80  # 불일치 위치를 찾을 때 줄과 성분명의 부분 일치 점수 하한
OCR_LOCATE_MIN_CHARS = 6  # 맞은 이름의 글자 수 합이 이보다 짧으면 우연으로 본다
OCR_GLUED_NAME_MIN_CHARS = 12  # 괄호가 끊겨 뭉친 이름을 다시 나눌 때 조각의 최소 길이
OCR_AUTOCONTRAST_CUTOFF = 1  # 양 끝에서 버리는 픽셀 비율(%)
OCR_DESKEW_SAMPLE_PX = 1000  # 각도를 잴 때 줄여 보는 긴 변
OCR_DESKEW_MAX_DEGREES = 10.0
OCR_DESKEW_STEP_DEGREES = 0.5
OCR_DESKEW_MIN_DEGREES = 1.0  # 이보다 작으면 돌리지 않는다(다시 샘플링하면 글자가 흐려진다)
OCR_RUNS_LOCAL_DIR = Path("data/processed/ocr_runs")  # 합성 이미지의 결과 (gitignore)
OCR_TEST_RUNS_PATH = Path("data/eval/ocr_test_runs.csv")  # test 1회 실행 기록(커밋)
OCR_HALLUCINATION_MIN_SIMILARITY = (
    60  # 자모 단위 유사도가 이보다 낮으면 오독이 아니라 환각으로 센다
)
OCR_HALLUCINATION_MIN_CONTAINED = 6  # 뭉친 이름 판정: 이 길이 이상의 정답 이름이 그대로 들어 있다
OCR_FABRICATED_PRECISION = 0.5  # 정밀도가 이보다 낮고
OCR_FABRICATED_MIN_EXTRA = 3  # 틀림·추가가 이 이상이면 지어냄 의심 (ADR-032)

# 공개 전 점검 (src/flipfact/release/public_check.py)
RELEASE_CHECK_BRAND_RUN_LENGTH = 6  # 브랜드 원문과 성분 이 개수만큼 이어서 겹치면 의심으로 본다
RELEASE_CHECK_REVISION_CHUNK = 200  # git grep에 한 번에 넘기는 리비전 수 (윈도우 명령줄 길이 제한)
RELEASE_CHECK_MAX_BLOB_BYTES = 8_000_000  # 이보다 큰 파일은 텍스트 점검에서 건너뛴다

# 분석 서비스 (src/flipfact/service/)
SERVICE_MAX_TEXT_CHARS = 5000  # 성분표 텍스트 최대 길이. 화장품 전성분은 보통 1,500자 안팎이다
SERVICE_MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 업로드 사진 최대 크기 (ADR-036)
SERVICE_MAX_IMAGE_PIXELS = 40_000_000  # 압축 폭탄 방어: 헤더의 가로×세로가 이보다 크면 열지 않는다
SERVICE_MAX_ALLERGIES = 10  # 프로필에 표시할 수 있는 알레르기 성분 수
SERVICE_MAX_ALLERGY_CHARS = 40  # 알레르기 성분 이름 하나의 최대 길이

# 사용 한도 (ADR-036, 사진·비용은 2026-12-23에 낮춤). 사진은 합계 안에서 더 엄격하게 센다
SERVICE_LIMIT_DAILY_TOTAL = 100  # 하루 전체 분석 건수 (사진 포함)
SERVICE_LIMIT_DAILY_PHOTO = 5  # 하루 사진 분석 건수
SERVICE_LIMIT_SESSION_TOTAL = 5  # 세션당 건수. 새로고침(새 세션)으로 우회된다 (ADR-036 한계)
SERVICE_LIMIT_SESSION_PHOTO = 1  # 세션당 사진 건수
# "물어보기"(라우터)는 분석 횟수와 따로 센다. 넘으면 규칙 라우터로 내려간다(비용 0).
SERVICE_LIMIT_DAILY_ASK = 200
SERVICE_LIMIT_SESSION_ASK = 20
# 물어보기(Q&A): 성분 이름으로 보지 않는 일반 낱말(사전에 같은 이름이 있어도)
QA_GENERIC_WORDS = frozenset(
    {
        "크림",
        "로션",
        "토너",
        "에센스",
        "세럼",
        "앰플",
        "샴푸",
        "비누",
        "오일",
        "성분",
        "제품",
        "화장품",
    }
)
QA_MAX_CANDIDATE_NAMES = 60  # 질문 하나에서 성분으로 대조하는 낱말 수의 상한
RECALL_MAX_QUERY_CHARS = 200  # 회수 조회에 넣는 제품 이름 길이 상한
ROUTER_MAX_OUTPUT_TOKENS = 4096  # 라우터 실험(ADR-002)과 같은 출력 상한
SERVICE_LIMIT_DAILY_COST_USD = 0.15  # 하루 비용 상한 (합산, 추정 비용). 하루 × 31일 < 콘솔 월 한도
SERVICE_CONSOLE_MONTHLY_LIMIT_USD = (
    5.00  # 데모 워크스페이스의 콘솔 월 한도. 사용자가 콘솔에서 정했고 코드는 강제하지 못한다
)
SERVICE_DAYS_IN_LONG_MONTH = 31  # 하루 상한이 월 한도 아래인지 따질 때 쓰는 가장 긴 달
DEGRADED_LLM_UNAVAILABLE = (
    "llm_unavailable"  # API 장애(월 한도·크레딧·429·연결)로 AI 설명 없이 낸 이유 코드
)
SERVICE_LIMIT_REQUEST_COST_USD = 0.05  # 요청 하나의 비용 상한
SERVICE_MAX_TRACKED_SESSIONS = (
    10_000  # 한도 카운터가 기억하는 세션 수. 넘으면 가장 오래된 것부터 잊는다
)
SERVICE_LEDGER_PATH = Path(
    "data/processed/service_cost.jsonl"
)  # 요청별 비용 기록 (gitignore: data/processed)
LATENCY_REPEATS = 3  # 지연 측정의 케이스당 반복 (ADR-054)
LANGSMITH_PROJECT = "flipfact-dev"
# 트레이스에 붙는 프롬프트 버전 태그. 노드가 쓰는 프롬프트를 바꾸면 함께 바꾼다
LANGSMITH_TAGS = ("draft_report_v3", "verify_claims_v1")

# 원장의 시간·비용을 노드별로 남기는 이름 (ADR-054). 이 밖의 이름은 버린다(입력이 키가 되지 않게)
LEDGER_NODES = frozenset(
    {
        "guard",
        "extract",
        "normalize",
        "check_rules",
        "retrieve",
        "draft_report",
        "verify",
        "finalize",
        "ocr",  # 비용만: extract 노드 안에서 일어나는 사진 읽기 호출
        "supervisor",  # 아래 셋은 "물어보기"의 LLM 호출
        "recall_agent",
        "qa_agent",
    }
)
SERVICE_LEDGER_ECHO_PREFIX = (
    "[ledger] "  # 표준 출력에도 같은 줄을 남긴다(배포 환경은 파일이 사라진다)
)
# 시작 로그 한 줄 (observability/startup.py). 배포 환경 로그에서 시작 시간·메모리를 읽는다
STARTUP_LOG_PREFIX = "[startup] "
STARTUP_DATA_STATUSES = (
    "already",
    "installed",
    "local",
    "skipped",
)  # deploy/startup.prepare_data의 결과
STARTUP_PROC_STATUS_PATH = Path("/proc/self/status")  # 리눅스에서 메모리(RSS)를 읽는 곳
SERVICE_LEDGER_OFF = "off"  # FLIPFACT_COST_LEDGER 값이 이것이면 파일 기록을 끈다
SERVICE_DAY_UTC_OFFSET_HOURS = 9  # 하루의 경계는 KST 자정 (한국은 서머타임이 없다)

# API (src/flipfact/api/)
SERVICE_MAX_REQUEST_BYTES = (
    SERVICE_MAX_IMAGE_BYTES + 512 * 1024
)  # 사진 + 멀티파트 머리글·프로필 필드
SERVICE_MAX_JSON_BYTES = 64 * 1024  # 텍스트 요청 본문 상한 (성분표는 5,000자 이하)
SERVICE_SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]{8,64}$"  # X-Session-Id 헤더 형식 (UUID 등)

# UI가 API를 HTTP로 부를 때 (FLIPFACT_API_URL). 분석은 LLM을 여러 번 부르므로 읽기 제한을 길게 둔다
API_CLIENT_CONNECT_TIMEOUT_S = 5.0
API_CLIENT_READ_TIMEOUT_S = 120.0
API_CLIENT_URL_PATTERN = (
    r"^https?://[^\s/?#]+(/[^\s?#]*)?$"  # http(s) 주소만. 질의·조각은 받지 않는다
)
API_CLIENT_MAX_ERROR_CHARS = 200  # 서버가 보낸 오류 문구를 화면에 쓸 때의 길이 상한

# 데모 예시 리포트 (src/flipfact/demo/)
DEMO_DIR = Path("data/demo")  # specs.json(입력)과 examples/(결과)를 커밋한다
DEMO_LABEL = "예시용 가상 목록"  # 화면에 항상 함께 표시한다 (ADR-036)
DEMO_MAX_COST_USD = 0.02  # 예시 3개를 만드는 한 번의 실행 상한 (사용자 승인, 2026-12-21)

# 로컬 서버 실행 (src/flipfact/devserver.py). 주소는 바꿀 수 없게 고정한다(CLAUDE.md 작업 규칙)
LOCAL_SERVER_HOST = "127.0.0.1"
LOCAL_API_PORT = 8000
LOCAL_UI_PORT = 8501
LOCAL_PORT_MIN = 1024  # 1024 미만은 관리자 권한이 필요한 포트다

# README 맨 위에 거는 UI 데모 GIF (src/flipfact/demo/ui_gif.py)
DEMO_GIF_MIN_SECONDS = 15.0  # 사용자 요청: 전체 15~20초
DEMO_GIF_MAX_SECONDS = 20.0
DEMO_GIF_MAX_BYTES = 5 * 1024 * 1024
DEMO_GIF_PALETTE_COLORS = 128  # 종이 질감과 작은 글자가 뭉개지지 않는 선에서 용량을 줄인다
DEMO_GIF_CAPTION_HEIGHT = 44  # 스크린샷 위에 붙이는 설명 줄의 높이(px)
DEMO_GIF_CAPTION_FONT_SIZE = 18
DEMO_GIF_CAPTION_BACKGROUND = (28, 24, 20)  # 거의 검정. 미색 종이 화면과 구분된다
DEMO_GIF_CAPTION_FOREGROUND = (244, 238, 226)
DEMO_GIF_FADE_STEPS = 1  # 장면 사이에 끼우는 중간 프레임 수
DEMO_GIF_FADE_MS = 70


# 배포 번들 (src/flipfact/deploy/, ADR-035)
DEPLOY_BUNDLE_MANIFEST = Path("data/manifests/deploy_bundle.json")  # 커밋. 번들의 해시·기준일
# 번들에 같이 넣는 출처·라이선스 파일. 데이터는 MIT가 아니라 출처의 조건을 따른다(ADR-041).
# 원본은 커밋하는 이 파일이고, 번들 안에서는 루트의 `DEPLOY_BUNDLE_NOTICE_NAME`으로 들어간다.
DEPLOY_BUNDLE_NOTICE_SOURCE = Path("data/manifests/deploy_bundle_ATTRIBUTION.md")
DEPLOY_BUNDLE_NOTICE_NAME = "ATTRIBUTION.md"
DEPLOY_BUNDLE_TARGET = Path("data/processed")  # 번들을 풀어 놓는 곳 (DB_PATH 등이 여기를 본다)
DEPLOY_BUNDLE_OUT_DIR = Path("data/processed/deploy")  # 빌더가 번들을 만드는 곳 (gitignore)
DEPLOY_BUNDLE_STAMP = ".flipfact_bundle.json"  # 검증을 통과해 설치했다는 표시(번들 sha256)
DEPLOY_BUNDLE_REPO_PATTERN = (
    r"^(?!\.{1,2}/)[A-Za-z0-9_.-]+/(?!\.{1,2}$)[A-Za-z0-9_.-]+$"  # owner/repo, "."·".." 이름 금지
)
DEPLOY_BUNDLE_TIMEOUT_SECONDS = 120.0  # 내려받기 요청 제한 시간
DEPLOY_BUNDLE_MAX_BYTES = 256 * 1024 * 1024  # 매니페스트가 이보다 큰 번들을 말하면 거부
# 번들 sqlite에 있어도 되는 테이블 전부. 목록 밖(브랜드·평가셋 파생물 등)이 있으면
# 번들을 만들지 않는다.
BUNDLE_ALLOWED_TABLES = frozenset(
    {
        "ingredients",
        "ingredient_cas",
        "ingredient_aliases",
        "annex_tables",
        "regulation_rules",
        "regulation_rule_cas",
        "regulation_rule_names",
        "regulation_api_entries",
        "build_meta",
    }
)
DEPLOY_BUNDLE_MAX_UNPACKED_BYTES = (
    1024 * 1024 * 1024
)  # 매니페스트 파일 크기 합의 상한 (압축 폭탄 방지)

# 화장대 (ADR-045). 파일은 사용자가 올리는 입력이라 상한을 둔다
WARDROBE_MAX_TOTAL_INGREDIENTS = 1_000  # 검사 한 번의 CPU 상한. 서비스 층에서 막는다 (ADR-045)
WARDROBE_CHECK_WAIT_S = 5.0  # 동시 검사는 1건. 앞 검사를 이만큼 기다리고 안 끝나면 거절한다
WARDROBE_MAX_PRODUCTS = 30
WARDROBE_MAX_FILE_BYTES = 2_000_000  # 상한까지 채운 화장대(약 1.5MB)가 다시 들어와야 한다
WARDROBE_MAX_NAME_CHARS = 60
WARDROBE_MAX_INGREDIENTS = 150
WARDROBE_MAX_INGREDIENT_CHARS = 100
REACTION_MIN_TROUBLE = 2  # 의심 성분 후보를 내는 데 필요한 "트러블" 제품 수
ROUTINE_RULES_PATH = RAW_DATA_DIR / "rules" / "routine_rules.yaml"  # 커밋 대상 (ADR-045)
MYTH_CHECKS_PATH = RAW_DATA_DIR / "rules" / "myth_checks.yaml"
