"""서버가 시작할 때 실제 부품을 조립한다. 환경 설정(.env)에서 모델과 키를 읽는다.

- 키가 없으면 LLM·사진 기능을 끄고 결정적 리포트만 낸다(데모·키 없는 배포).
- 기본 모델이 아닌 모델이 설정돼 있으면 **시작을 거부한다**(큰 모델은 승인 뒤에만, 비용 보호).
- 실제 호출은 요청이 들어올 때만 일어난다. 여기서는 클라이언트도 만들지 않는다(요청마다 만든다).
"""

from __future__ import annotations

from flipfact import config
from flipfact.agent.factory import build_agent_deps
from flipfact.api.main import Runtime
from flipfact.clients.llm_factory import build_real_llm, build_real_vision
from flipfact.deploy.startup import prepare_data
from flipfact.observability.ledger import ledger_from_setting
from flipfact.observability.startup import StartupTimer
from flipfact.observability.tracing import force_tracing_off
from flipfact.service.ask import AskService
from flipfact.service.compare import CompareService
from flipfact.service.factory import make_plain_service, make_service_factory
from flipfact.service.guarded import GuardedAnalysis
from flipfact.service.ingredients import SqliteIngredientReader
from flipfact.service.limits import UsageLimiter
from flipfact.service.recall import load_recall_lookup
from flipfact.service.wardrobe import build_wardrobe_service


def build_runtime() -> Runtime:
    force_tracing_off()  # 사용자 입력을 밖으로 보내지 않는다 (ADR-054)
    settings = config.get_settings()
    timer = StartupTimer()
    with timer.phase("data"):
        # 데이터 번들 검증. 어긋나면 예외로 시작하지 않는다 (ADR-035)
        data_status = prepare_data(settings)
    models = {settings.llm_model, settings.llm_judge_model}
    unapproved = models - config.LLM_MODELS_WITHOUT_CONFIRMATION
    if unapproved:
        raise RuntimeError(
            f"모델 {sorted(unapproved)}은 기본 모델({config.DEV_LLM_MODEL})이 아니다. "
            "웹 서비스는 비용 보호를 위해 기본 모델만 쓴다. 큰 모델은 승인 뒤에 코드로 허용한다."
        )
    with timer.phase("model"):
        base = build_agent_deps(
            None, None
        )  # 정규화 모델·규칙·색인: 한 번만 만들어 요청들이 공유한다
    has_key = settings.anthropic_api_key is not None
    factory = make_service_factory(
        base,
        llm_builder=_llm(settings.llm_model, config.DRAFT_MAX_OUTPUT_TOKENS) if has_key else None,
        judge_builder=(
            _llm(settings.llm_judge_model, config.VERIFY_MAX_OUTPUT_TOKENS) if has_key else None
        ),
        vision_builder=(
            (
                lambda: build_real_vision(
                    settings.llm_model, max_output_tokens=config.OCR_MAX_OUTPUT_TOKENS
                )
            )
            if has_key
            else None
        ),
    )
    limiter = UsageLimiter()
    ledger = ledger_from_setting(settings.cost_ledger)
    plain = make_plain_service(base)
    recalls = load_recall_lookup(config.RECALL_DB_PATH)
    ask = AskService(
        plain,
        recalls,
        limiter,
        llm_builder=(
            _llm(settings.llm_model, config.ROUTER_MAX_OUTPUT_TOKENS) if has_key else None
        ),
        ledger=ledger,
    )
    reader = SqliteIngredientReader(config.DB_PATH, base.checker)
    timer.finish(data_status)  # `[startup]` 한 줄. 조립이 끝났을 때만 남긴다
    return Runtime(
        analysis=GuardedAnalysis(limiter, factory, ledger=ledger),
        limiter=limiter,
        ingredients=reader,
        data_info=reader.data_info(),
        llm_enabled=has_key,
        photo_enabled=has_key,
        wardrobe=build_wardrobe_service(base.normalizer, base.same_ingredient),
        ask=ask,
        compare=CompareService(plain),
        recalls=recalls,
    )


def _llm(model: str, max_output_tokens: int):  # type: ignore[no-untyped-def]
    return lambda: build_real_llm(model, max_output_tokens=max_output_tokens)
