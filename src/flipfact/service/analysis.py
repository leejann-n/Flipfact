"""분석 서비스. 에이전트 그래프를 감싸서 입력 검증, 사진 디코딩, 진행 이벤트, 프로필 안내를 더한다.

- API(FastAPI)와 UI(Streamlit)가 **같은 서비스**를 쓴다. 로컬은 HTTP로, 배포 환경은 직접 호출한다.
- 사진은 메모리에서만 디코딩하고 디스크에 쓰지 않는다(ADR-036).
  사용자 입력을 남기는 로그는 거부한다.
- 프로필(임신·수유, 알레르기)은 LLM에게 주지 않는다. 코드가 안내 문장만 덧붙인다.
"""

from __future__ import annotations

import io
import re
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

from PIL import Image, ImageOps, UnidentifiedImageError

from flipfact import config
from flipfact.agent.graph import AgentDeps, build_graph
from flipfact.agent.guardrails import NOTICES
from flipfact.agent.models import AnalysisReport
from flipfact.analyze import Analysis
from flipfact.service.models import (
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
# 화면과 안내문에 그대로 보인다. 정규화 모듈로 별칭·영문명까지 찾는 확장은 Phase 08 백로그다.
ALLERGY_SCOPE_NOTE = (
    "알레르기 표시는 성분표 표기와 글자가 같은 것만 찾는다. "
    "별칭이나 영문명으로 적힌 같은 성분은 찾지 못한다."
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
            text = request.text.strip()
            if not text:
                raise InvalidRequestError("empty_text", "성분표가 비어 있습니다.")
            if len(text) > config.SERVICE_MAX_TEXT_CHARS:
                raise InvalidRequestError(
                    "text_too_long",
                    f"성분표는 {config.SERVICE_MAX_TEXT_CHARS}자 이하로 보내 주세요.",
                )
            state["text"] = text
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
        notes = profile_notes(prepared.profile, report.analysis)
        yield ResultEvent(
            report=report.model_copy(update={"profile_notes": notes}),
            degraded_reason=config.DEGRADED_LLM_UNAVAILABLE if unavailable else None,
        )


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


def _squash(name: str) -> str:
    """대소문자·공백·기호를 무시하고 비교하려고 글자와 숫자만 남긴다."""
    return re.sub(r"[^0-9a-z가-힣]", "", name.casefold())


def allergy_on_label(allergy: str, token_texts: Iterable[str]) -> bool:
    """알레르기 이름이 성분표 토큰과 글자가 같은가(대소문자·공백·기호 무시). 별칭은 못 찾는다."""
    key = _squash(allergy)
    return bool(key) and any(_squash(text) == key for text in token_texts)


def profile_notes(profile: Profile, analysis: Analysis) -> list[str]:
    """프로필 안내 문장. 코드가 만들며 의학적 판단이 아니다. 알레르기는 이름이 같은 것만 찾는다."""
    notes: list[str] = []
    if profile.pregnant_or_nursing:
        notes.append(NOTICES["임신·수유"])
    if profile.allergies:
        notes.append(ALLERGY_SCOPE_NOTE)
    texts = [t.text for t in analysis.tokens]
    for allergy in profile.allergies:
        if allergy_on_label(allergy, texts):
            notes.append(f"내가 표시한 '{allergy}'이(가) 성분표에 있다.")
        else:
            notes.append(
                f"내가 표시한 '{allergy}'은(는) 성분표에서 같은 이름으로 찾지 못했다. "
                "다른 이름으로 적혔거나 읽지 못한 성분일 수 있어 없다는 뜻은 아니다."
            )
    return notes
