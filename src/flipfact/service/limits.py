"""사용 한도: 하루·세션 건수, 사진 별도 한도, 하루 비용 상한 (ADR-036).

- 텍스트가 한도에 닿으면 **거부하지 않고** LLM 없는 결정적 리포트로 내린다(비용 0).
- 사진은 닿으면 **막는다**. 사진은 OCR 호출이 먼저 나가고 개인정보이기도 해서 더 엄격하다.
- 사진 요청은 사진 한도와 전체 한도 **둘 다**에 센다(사진 20건은 하루 100건 안에 들어 있다).
- 하루의 경계는 KST 자정이다.
- 세션 id가 없는 요청(`None`)은 세션 한도 없이 하루 한도만 적용한다(ADR-036).
- 카운터는 프로세스 메모리에 있다. 재시작하면 0으로 돌아가고, 세션 한도는 새로고침으로 우회된다.
  그래서 실질 방어선은 하루 전체 건수와 비용 상한이고, 마지막 방어선은 콘솔의 월 한도다(ADR-036).
- 결정적 요청(LLM 없음)은 세지 않는다. 이 요청의 CPU 부담은 따로 제한하지 않았다(ADR-036 열린 질문).
- "물어보기"(`admit_ask`)는 분석 건수와 따로 세고, 비용은 같은 하루 상한에 합산한다(ADR-051).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from flipfact import config

KST = timezone(timedelta(hours=config.SERVICE_DAY_UTC_OFFSET_HOURS))

Kind = Literal["text", "photo", "ask"]
Granted = Literal["full", "deterministic"]


@dataclass(frozen=True)
class UsageLimits:
    daily_total: int = config.SERVICE_LIMIT_DAILY_TOTAL
    daily_photo: int = config.SERVICE_LIMIT_DAILY_PHOTO
    session_total: int = config.SERVICE_LIMIT_SESSION_TOTAL
    session_photo: int = config.SERVICE_LIMIT_SESSION_PHOTO
    daily_ask: int = config.SERVICE_LIMIT_DAILY_ASK
    session_ask: int = config.SERVICE_LIMIT_SESSION_ASK
    daily_cost_usd: float = config.SERVICE_LIMIT_DAILY_COST_USD
    request_cost_usd: float = config.SERVICE_LIMIT_REQUEST_COST_USD


class LimitExceededError(Exception):
    """사진 요청이 한도에 닿았다. `code`는 API의 에러 코드로 그대로 쓴다."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Admission:
    """요청 하나가 받은 허가. 끝나면 `settle`(또는 실패하면 `release`)로 돌려준다."""

    kind: Kind
    session_id: str | None  # None이면 세션 한도 없이 하루 한도만 적용된 요청
    day: date
    mode: Granted
    budget_usd: float  # 이 요청이 쓸 수 있는 최대 비용 (BudgetGuard에 넘긴다)
    degraded_reason: str | None = None
    counted: bool = True  # 건수를 세었는가 (결정적 요청은 세지 않는다)


@dataclass
class _Counts:
    total: int = 0
    photo: int = 0
    ask: int = 0


@dataclass
class _Day:
    day: date
    counts: _Counts = field(default_factory=_Counts)
    spent_usd: float = 0.0


@dataclass(frozen=True)
class Usage:
    day: str
    daily_remaining: int
    daily_photo_remaining: int
    session_remaining: int | None  # None = 세션 id가 없어 세션 한도가 없다
    session_photo_remaining: int | None
    spent_usd: float
    daily_cost_usd: float


DEGRADE_MESSAGES = {
    "session_limit": "이 화면의 AI 설명 사용 한도를 모두 썼다.",
    "daily_limit": "오늘 서비스 전체의 AI 설명 사용 한도를 모두 썼다.",
    "daily_cost_cap": "오늘 서비스의 AI 비용 한도에 닿았다.",
    config.DEGRADED_LLM_UNAVAILABLE: "AI 설명을 만드는 서비스에 지금 연결하지 못했다.",
}


PHOTO_BLOCKED_HINT = "사진 분석은 막고 있으니 성분표를 글자로 붙여 넣거나 예시 리포트를 봐 주세요."


class UsageLimiter:
    def __init__(
        self,
        limits: UsageLimits | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.limits = limits or UsageLimits()
        self._now = now or (lambda: datetime.now(KST))
        self._lock = threading.Lock()
        self._today = _Day(day=self._current_day())
        # 세션 id → (세션의 날짜별이 아니라) 세션 전체 건수. 오래 안 쓴 것부터 잊는다.
        self._sessions: OrderedDict[str, _Counts] = OrderedDict()

    @property
    def tracked_sessions(self) -> int:
        return len(self._sessions)

    # ---- 허가 ----

    def admit(
        self, kind: Kind, session_id: str | None, requested_mode: Granted = "full"
    ) -> Admission:
        with self._lock:
            day = self._roll_day()
            session = self._session(session_id) if session_id is not None else None
            if kind == "photo":
                self._check_photo(day, session)  # 막히면 예외
            elif requested_mode == "deterministic":
                return self._free(kind, session_id, day.day)
            else:
                reason = self._degrade_reason(day, session)
                if reason:
                    return self._free(kind, session_id, day.day, reason)
            remaining = self.limits.daily_cost_usd - day.spent_usd
            budget = min(self.limits.request_cost_usd, remaining)
            day.counts.total += 1
            if session is not None:
                session.total += 1
            if kind == "photo":
                day.counts.photo += 1
                if session is not None:
                    session.photo += 1
            return Admission(kind, session_id, day.day, "full", budget)

    def admit_ask(self, session_id: str | None) -> Admission:
        """'물어보기' 한 건. 한도에 닿으면 거부하지 않고 LLM 없는 허가를 준다."""
        with self._lock:
            day = self._roll_day()
            session = self._session(session_id) if session_id is not None else None
            reason = None
            if day.spent_usd >= self.limits.daily_cost_usd:
                reason = "daily_cost_cap"
            elif day.counts.ask >= self.limits.daily_ask:
                reason = "ask_daily_limit"
            elif session is not None and session.ask >= self.limits.session_ask:
                reason = "ask_session_limit"
            if reason:
                return self._free("ask", session_id, day.day, reason)
            budget = min(self.limits.request_cost_usd, self.limits.daily_cost_usd - day.spent_usd)
            day.counts.ask += 1
            if session is not None:
                session.ask += 1
            return Admission("ask", session_id, day.day, "full", budget)

    def settle(self, admission: Admission, cost_usd: float) -> float:
        """끝난 요청의 (추정) 비용을 오늘 합계에 더하고, 더한 뒤의 오늘 합계를 돌려준다."""
        with self._lock:
            day = self._roll_day()
            if admission.day == day.day:  # 자정을 넘겨 끝난 요청은 어제 합계에 더하지 않는다
                day.spent_usd += cost_usd
            return day.spent_usd

    def release(self, admission: Admission) -> None:
        """일을 하기 전에 실패한 요청(잘못된 입력)의 건수를 돌려준다."""
        if not admission.counted:
            return
        with self._lock:
            day = self._roll_day()
            if admission.day != day.day:
                return
            session = self._sessions.get(admission.session_id) if admission.session_id else None
            day.counts.total -= 1
            if session is not None:
                session.total -= 1
            if admission.kind == "photo":
                day.counts.photo -= 1
                if session is not None:
                    session.photo -= 1

    def seconds_until_reset(self) -> int:
        """다음 KST 자정까지 남은 초. 하루 한도에 닿은 요청에 `Retry-After`로 알려 준다."""
        now = self._now()
        if now.tzinfo is None:
            raise ValueError("시계는 시간대가 있는 시각을 돌려줘야 한다 (하루 경계가 KST라서)")
        local = now.astimezone(KST)
        midnight = datetime.combine(local.date() + timedelta(days=1), time.min, tzinfo=KST)
        return int((midnight - local).total_seconds())

    def usage(self, session_id: str | None) -> Usage:
        with self._lock:
            day = self._roll_day()
            session = self._sessions.get(session_id, _Counts()) if session_id is not None else None
            lim = self.limits
            return Usage(
                day=day.day.isoformat(),
                daily_remaining=max(0, lim.daily_total - day.counts.total),
                daily_photo_remaining=max(0, lim.daily_photo - day.counts.photo),
                session_remaining=None
                if session is None
                else max(0, lim.session_total - session.total),
                session_photo_remaining=(
                    None if session is None else max(0, lim.session_photo - session.photo)
                ),
                spent_usd=day.spent_usd,
                daily_cost_usd=lim.daily_cost_usd,
            )

    # ---- 내부 (잠금 안에서만 부른다) ----

    def _current_day(self) -> date:
        now = self._now()
        if now.tzinfo is None:
            raise ValueError("시계는 시간대가 있는 시각을 돌려줘야 한다 (하루 경계가 KST라서)")
        return now.astimezone(KST).date()

    def _roll_day(self) -> _Day:
        today = self._current_day()
        if today != self._today.day:
            self._today = _Day(day=today)
        return self._today

    def _session(self, session_id: str) -> _Counts:
        counts = self._sessions.pop(session_id, None) or _Counts()
        self._sessions[session_id] = counts  # 가장 최근으로 옮긴다
        while len(self._sessions) > config.SERVICE_MAX_TRACKED_SESSIONS:
            self._sessions.popitem(last=False)
        return counts

    def _degrade_reason(self, day: _Day, session: _Counts | None) -> str | None:
        if day.spent_usd >= self.limits.daily_cost_usd:
            return "daily_cost_cap"
        if day.counts.total >= self.limits.daily_total:
            return "daily_limit"
        if session is not None and session.total >= self.limits.session_total:
            return "session_limit"
        return None

    def _check_photo(self, day: _Day, session: _Counts | None) -> None:
        lim = self.limits
        blocked: tuple[str, str] | None = None
        if session is not None and session.photo >= lim.session_photo:
            blocked = ("photo_session_limit", "이 화면의 사진 분석 한도를 모두 썼다.")
        elif day.counts.photo >= lim.daily_photo:
            blocked = ("photo_daily_limit", "오늘 서비스 전체의 사진 분석 한도를 모두 썼다.")
        elif day.spent_usd >= lim.daily_cost_usd:
            blocked = ("photo_daily_cost_cap", "오늘 서비스의 AI 비용 한도에 닿았다.")
        elif day.counts.total >= lim.daily_total or (
            session is not None and session.total >= lim.session_total
        ):
            blocked = ("photo_total_limit", "AI 설명 사용 한도를 모두 썼다.")
        if blocked:
            code, why = blocked
            raise LimitExceededError(code, f"{why} {PHOTO_BLOCKED_HINT}")

    @staticmethod
    def _free(
        kind: Kind, session_id: str | None, day: date, reason: str | None = None
    ) -> Admission:
        return Admission(kind, session_id, day, "deterministic", 0.0, reason, counted=False)
