"""분석 서비스. 에이전트 그래프를 감싸서 입력 검증, 사진 디코딩, 진행 이벤트, 프로필 안내를 더한다.

- API(FastAPI)와 UI(Streamlit)가 **같은 서비스**를 쓴다. 로컬은 HTTP로, 배포 환경은 직접 호출한다.
- 사진은 메모리에서만 디코딩하고 디스크에 쓰지 않는다(ADR-036).
  사용자 입력을 남기는 로그는 거부한다.
- 프로필(임신·수유, 알레르기)은 LLM에게 주지 않는다. 코드가 안내 문장만 덧붙인다.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace

from PIL import Image, ImageOps, UnidentifiedImageError

from flipfact import config
from flipfact.agent.graph import AgentDeps, build_graph
from flipfact.agent.models import AnalysisReport
from flipfact.analyze import Analysis, Normalizer
from flipfact.personalize.allergy import LabelToken, allergy_message, check_allergy
from flipfact.rag.retriever import Retriever
from flipfact.service.models import (
    AllergyItem,
    AnalysisRequest,
    InvalidRequestError,
    Mode,
    Profile,
    ProgressEvent,
    ResultEvent,
)

LABELS = {
    "guard": "입력 확인",
    "extract": "성분표 읽기",
    "normalize": "성분 이름 맞추기",
    "check_rules": "규정 검사",
    "retrieve": "근거 찾기",
    "draft_report": "설명 쓰기",
    "verify": "근거 검증",
    "finalize": "리포트 정리",
}
PHOTO_EXTRACT_LABEL = "사진에서 성분 읽기"
ATTEMPT_NODES = ("draft_report", "verify")
# 화면과 안내문에 그대로 보인다(존댓말, ADR-044 결정 17). 범위는 A4 평가로 정한 사실만 적는다.
ALLERGY_SCOPE_NOTE = (
    "알레르기 표시는 글자가 같은 이름뿐 아니라, 식약처 성분 사전에 있는 같은 성분의 "
    "별칭·영문명도 비교합니다. 사전에 없는 이름(예: 오래된 이름)은 확인하지 못할 수 있고, "
    "그럴 때는 그렇다고 알려 드립니다. 향료·파라벤류처럼 여러 성분을 묶은 이름은 판정하지 않습니다."
)
PREGNANCY_NOTE = (
    "임신·수유 중 사용 가능 여부는 이 분석으로 판단할 수 없습니다. 의사·약사와 상의하세요."
)


@dataclass
class _Prepared:
    state: dict
    mode: Mode
    profile: Profile
    photo: bool


class AnalysisService:
    def __init__(self, deps: AgentDeps) -> None:
        if deps.guard_log_path is not None or deps.verify_log_path is not None:
            raise ValueError(
                "웹 서비스는 사용자 입력을 남기는 로그(guard_log, verify_log)를 쓰지 않는다"
            )
        self._has_ocr = deps.ocr is not None
        self._deps = deps
        self._graphs: dict[str, object] = {}  # 쓰는 모드의 그래프만 처음 쓸 때 컴파일한다

    def _graph(self, mode: Mode):  # type: ignore[no-untyped-def]
        if mode not in self._graphs:
            deps = self._deps if mode == "full" else replace(self._deps, llm=None, judge_llm=None)
            self._graphs[mode] = build_graph(deps)
        return self._graphs[mode]

    @property
    def normalizer(self) -> Normalizer:
        return self._deps.normalizer

    @property
    def same_ingredient(self) -> Callable[[str, str], bool] | None:
        return self._deps.same_ingredient

    @property
    def retriever(self) -> Retriever | None:
        return self._deps.retriever

    def check_text(self, text: str) -> str:
        """질문 같은 자유 입력의 공통 검사(빈 값·길이)."""
        return _checked_text(text, "empty_text", "입력이 비어 있습니다.", "입력은")

    def analyze(self, request: AnalysisRequest) -> AnalysisReport:
        """진행 이벤트를 모두 소비하고 최종 리포트만 돌려준다 (스트리밍과 같은 경로)."""
        result = None
        for event in self.stream(request):
            if isinstance(event, ResultEvent):
                result = event
        assert result is not None
        return result.report

    def stream(self, request: AnalysisRequest) -> Iterator[ProgressEvent | ResultEvent]:
        """입력을 먼저 검증하고(잘못되면 여기서 바로 예외), 노드가 끝날 때마다 이벤트를 낸다."""
        prepared = self._prepare(request)
        return self._run(prepared)

    # ---- 검증 ----

    def _prepare(self, request: AnalysisRequest) -> _Prepared:
        has_text, has_image = request.text is not None, request.image_bytes is not None
        if has_text and has_image:
            raise InvalidRequestError("both_inputs", "성분표 텍스트와 사진 중 하나만 보내 주세요.")
        if not has_text and not has_image:
            raise InvalidRequestError("no_input", "성분표 텍스트나 사진을 보내 주세요.")
        _check_profile(request.profile)
        state: dict = {"question": request.question, "run_id": uuid.uuid4().hex[:12]}
        if request.text is not None:
            state["text"] = _checked_text(
                request.text, "empty_text", "성분표가 비어 있습니다.", "성분표는"
            )
        else:
            if not self._has_ocr:
                raise InvalidRequestError(
                    "photo_unavailable", "이 서버에서는 사진 입력을 쓸 수 없습니다."
                )
            assert request.image_bytes is not None
            state["image"] = decode_image(request.image_bytes)
        return _Prepared(state, request.mode, request.profile, photo=has_image)

    # ---- 실행 ----

    def _run(self, prepared: _Prepared) -> Iterator[ProgressEvent | ResultEvent]:
        graph = self._graph(prepared.mode)
        report: AnalysisReport | None = None
        attempt = 0
        unavailable = False
        for update in graph.stream(prepared.state, stream_mode="updates"):
            for node, delta in update.items():
                unavailable = unavailable or bool(delta.get("llm_unavailable"))
                if node == "draft_report":
                    attempt = delta.get("attempts", attempt + 1)
                label = (
                    PHOTO_EXTRACT_LABEL if node == "extract" and prepared.photo else LABELS[node]
                )
                yield ProgressEvent(
                    node=node, label=label, attempt=attempt if node in ATTEMPT_NODES else None
                )
                if node == "finalize":
                    report = delta["report"]
        assert report is not None
        notes = profile_notes(
            prepared.profile, report.analysis, self._deps.normalizer, self._deps.same_ingredient
        )
        yield ResultEvent(
            report=report.model_copy(update={"profile_notes": notes}),
            degraded_reason=config.DEGRADED_LLM_UNAVAILABLE if unavailable else None,
        )


def _checked_text(text: str, empty_code: str, empty_message: str, subject: str) -> str:
    text = text.strip()
    if not text:
        raise InvalidRequestError(empty_code, empty_message)
    if len(text) > config.SERVICE_MAX_TEXT_CHARS:
        raise InvalidRequestError(
            "text_too_long", f"{subject} {config.SERVICE_MAX_TEXT_CHARS}자 이하로 보내 주세요."
        )
    return text


def decode_image(data: bytes) -> Image.Image:
    """업로드 바이트를 메모리에서 연다. 휴대폰 사진의 회전 정보(EXIF)를 반영하고 RGB로 바꾼다."""
    if len(data) > config.SERVICE_MAX_IMAGE_BYTES:
        mb = config.SERVICE_MAX_IMAGE_BYTES // (1024 * 1024)
        raise InvalidRequestError("image_too_large", f"사진은 {mb}MB 이하로 보내 주세요.")
    try:
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > config.SERVICE_MAX_IMAGE_PIXELS:
            raise InvalidRequestError("image_too_large", "사진의 해상도가 너무 큽니다.")
        return ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise InvalidRequestError("bad_image", "사진 파일을 열 수 없습니다.") from error


def _check_profile(profile: Profile) -> None:
    too_many = len(profile.allergies) > config.SERVICE_MAX_ALLERGIES
    too_long = any(len(a) > config.SERVICE_MAX_ALLERGY_CHARS for a in profile.allergies)
    if too_many or too_long:
        raise InvalidRequestError(
            "bad_profile",
            f"알레르기 성분은 {config.SERVICE_MAX_ALLERGIES}개, 이름은 "
            f"{config.SERVICE_MAX_ALLERGY_CHARS}자 이하로 적어 주세요.",
        )


def profile_notes(
    profile: Profile,
    analysis: Analysis,
    normalizer: Normalizer,
    same: Callable[[str, str], bool] | None = None,
) -> list[str]:
    """프로필 안내 문장. 코드가 만들며 의학적 판단이 아니다. 알레르기는 ADR-044 결정 15를 따른다."""
    notes: list[str] = []
    if profile.pregnant_or_nursing:
        notes.append(PREGNANCY_NOTE)
    if profile.allergies:
        notes.append(ALLERGY_SCOPE_NOTE)
    notes += [
        a.message for a in allergy_items(profile.allergies, analysis.tokens, normalizer, same)
    ]
    return notes


def allergy_items(
    allergies: Iterable[str],
    tokens: Sequence[LabelToken],
    normalizer: Normalizer,
    same: Callable[[str, str], bool] | None = None,
) -> list[AllergyItem]:
    """알레르기 이름마다 상태와 문장. 웹 안내와 MCP가 같은 판정을 쓴다."""
    kwargs = {"same": same} if same is not None else {}
    results = [check_allergy(a, tokens, normalizer, **kwargs) for a in allergies]
    return [
        AllergyItem(
            allergy=r.allergy,
            status=r.status,
            message=allergy_message(r),
            token_text=r.token_text,
            unidentified_count=r.unidentified_count,
        )
        for r in results
    ]
