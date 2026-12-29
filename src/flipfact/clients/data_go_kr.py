"""공공데이터포털(data.go.kr) 오픈API 클라이언트.

- 페이지 단위로 전체 수집하고, 받은 원본 응답을 날짜별로 그대로 저장한다.
  같은 날 다시 실행하면 저장된 파일을 읽어서 네트워크를 쓰지 않는다. (재현성)
- 이 API들은 **에러도 HTTP 200으로 보낸다.** 그래서 상태 코드가 아니라 본문의
  `header.resultCode`(정상은 "00")로 성공 여부를 판단한다.
- 인증키는 요청 URL에 들어가므로, 예외 메시지·로그·저장 파일에 절대 남기지 않는다.
"""

import json
import math
import ssl
import time
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any, Self

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr

from flipfact.config import (
    DATA_GO_KR_BACKOFF_SECONDS,
    DATA_GO_KR_MAX_PAGE_SIZE,
    DATA_GO_KR_MAX_RETRIES,
    DATA_GO_KR_TIMEOUT_SECONDS,
    RAW_DATA_DIR,
)

RESULT_OK = "00"
REDACTED = "<KEY>"
SNIPPET_LENGTH = 200
RETRYABLE_STATUS = {429}  # 5xx는 별도로 모두 재시도한다


class DataGoKrService(BaseModel):
    """호출할 서비스 하나. `name`은 원본 저장 폴더 이름으로 쓴다."""

    model_config = ConfigDict(frozen=True)

    name: str
    base_url: str
    operation: str

    @property
    def url(self) -> str:
        return f"{self.base_url}/{self.operation}"


# 2026-12-15에 실제 호출로 확인한 서비스. 나머지 서비스는 해당 Phase에서 확인 후 추가한다.
INGREDIENTS = DataGoKrService(
    name="ingredients",
    base_url="https://apis.data.go.kr/1471000/CsmtcsIngdCpntInfoService01",
    operation="getCsmtcsIngdCpntInfoService01",
)
REGULATIONS = DataGoKrService(
    name="regulations",
    base_url="https://apis.data.go.kr/1471000/CsmtcsReglMaterialInfoService",
    operation="getCsmtcsReglMaterialInfoService",
)
# 2026-12-29에 실제 호출로 확인 (전체 29건, items는 평평한 객체 목록)
RECALLS = DataGoKrService(
    name="recalls",
    base_url="https://apis.data.go.kr/1471000/CsmtcsRtrvlSleStpgeInfo",
    operation="getCsmtcsRtrvlSleStpgeInfo",
)


class ApiPage(BaseModel):
    service: str
    page_no: int
    num_of_rows: int
    total_count: int
    items: list[dict[str, Any]]


class DataGoKrError(RuntimeError):
    """호출·응답 처리 실패. 메시지에 요청 URL(인증키 포함)을 넣지 않는다."""


class DataGoKrApiError(DataGoKrError):
    """서버가 HTTP 200으로 돌려준 에러(`resultCode`가 00이 아님) 또는 JSON이 아닌 응답."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"data.go.kr 응답 오류 [{code}] {message}")
        self.code = code
        self.message = message


class DataGoKrClient:
    def __init__(
        self,
        service_key: SecretStr,
        *,
        raw_dir: Path = RAW_DATA_DIR / "data_go_kr",
        snapshot_date: date | None = None,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = DATA_GO_KR_MAX_RETRIES,
        backoff_seconds: float = DATA_GO_KR_BACKOFF_SECONDS,
        timeout_seconds: float = DATA_GO_KR_TIMEOUT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._key = service_key.get_secret_value()
        self._raw_dir = raw_dir
        self._snapshot = snapshot_date or date.today()
        self._max_retries = max_retries
        self._backoff = backoff_seconds
        self._sleep = sleep
        if transport is not None:
            self._http = httpx.Client(transport=transport, timeout=timeout_seconds)
        else:
            # httpx 기본 인증서 목록(certifi)은 HTTPS를 가로채는 보안 프로그램의 인증서를 모른다.
            # 운영체제 인증서 저장소를 쓰는 표준 라이브러리 설정을 그대로 쓴다.
            self._http = httpx.Client(verify=ssl.create_default_context(), timeout=timeout_seconds)

    # ---- 수명 관리 ----
    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ---- 공개 API ----
    def fetch_page(
        self,
        service: DataGoKrService,
        page_no: int,
        num_of_rows: int = DATA_GO_KR_MAX_PAGE_SIZE,
        **filters: str,
    ) -> ApiPage:
        """한 페이지를 호출한다. 저장·캐시는 하지 않는다. 검색 조건은 `filters`로 넘긴다."""
        self._validate(page_no, num_of_rows)
        text = self._request_text(service, page_no, num_of_rows, filters)
        return self._parse(service, text, page_no, num_of_rows)

    def iter_pages(
        self, service: DataGoKrService, num_of_rows: int = DATA_GO_KR_MAX_PAGE_SIZE
    ) -> Iterator[ApiPage]:
        """전체 페이지를 차례로 돌려준다.

        원본 응답은 저장하고, 이미 저장된 페이지는 다시 호출하지 않는다.
        """
        self._validate(1, num_of_rows)
        first = self._load_or_fetch(service, 1, num_of_rows)
        yield first
        pages = math.ceil(first.total_count / num_of_rows)
        for page_no in range(2, pages + 1):
            page = self._load_or_fetch(service, page_no, num_of_rows)
            if page.total_count != first.total_count:
                raise DataGoKrError(
                    f"{service.name}: 수집 중 totalCount가 바뀌었다 "
                    f"({first.total_count} -> {page.total_count}). 다시 수집해야 한다."
                )
            yield page

    def raw_path(self, service: DataGoKrService, page_no: int, num_of_rows: int) -> Path:
        folder = self._raw_dir / self._snapshot.strftime("%Y%m%d") / service.name
        return folder / f"p{page_no:04d}_n{num_of_rows}.json"

    # ---- 내부 ----
    @staticmethod
    def _validate(page_no: int, num_of_rows: int) -> None:
        if page_no < 1:
            raise ValueError(f"page_no는 1 이상이어야 한다: {page_no}")
        if not 1 <= num_of_rows <= DATA_GO_KR_MAX_PAGE_SIZE:
            raise ValueError(
                f"num_of_rows는 1~{DATA_GO_KR_MAX_PAGE_SIZE}이어야 한다: {num_of_rows}"
            )

    def _redact(self, text: str) -> str:
        return text.replace(self._key, REDACTED) if self._key else text

    def _load_or_fetch(self, service: DataGoKrService, page_no: int, num_of_rows: int) -> ApiPage:
        path = self.raw_path(service, page_no, num_of_rows)
        if path.exists():
            return self._parse(service, path.read_text(encoding="utf-8"), page_no, num_of_rows)
        text = self._request_text(service, page_no, num_of_rows, {})
        page = self._parse(service, text, page_no, num_of_rows)  # 성공한 응답만 저장한다
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
        return page

    def _request_text(
        self,
        service: DataGoKrService,
        page_no: int,
        num_of_rows: int,
        filters: dict[str, str],
    ) -> str:
        params = {
            "serviceKey": self._key,
            "type": "json",
            "pageNo": str(page_no),
            "numOfRows": str(num_of_rows),
            **filters,
        }
        what = f"{service.name} page {page_no}"
        last_problem = ""
        for attempt in range(self._max_retries + 1):
            if attempt:
                self._sleep(self._backoff * 2 ** (attempt - 1))
            try:
                response = self._http.get(service.url, params=params)
            except httpx.TransportError as error:
                # 원래 예외의 메시지·연결 정보에 URL(인증키)이 들어갈 수 있어 내용을 옮기지 않는다.
                last_problem = f"연결 오류({type(error).__name__})"
                continue
            status = response.status_code
            if status >= 500 or status in RETRYABLE_STATUS:
                last_problem = f"HTTP {status}"
                continue
            if status != 200:
                raise DataGoKrError(f"{what}: HTTP {status}")
            return self._redact(response.text)
        raise DataGoKrError(f"{what}: 재시도 {self._max_retries}회 후에도 실패 ({last_problem})")

    def _parse(
        self, service: DataGoKrService, text: str, page_no: int, num_of_rows: int
    ) -> ApiPage:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            snippet = self._redact(text)[:SNIPPET_LENGTH]
            raise DataGoKrApiError("NON_JSON", f"JSON이 아닌 응답: {snippet!r}") from None
        if not isinstance(data, dict):
            raise DataGoKrApiError("NON_OBJECT", "응답이 JSON 객체가 아니다")
        header = data.get("header") or {}
        code = str(header.get("resultCode", "")) or "UNKNOWN"
        if code != RESULT_OK:
            raise DataGoKrApiError(code, self._redact(str(header.get("resultMsg", ""))).strip())
        body = data.get("body")
        if not isinstance(body, dict) or "totalCount" not in body:
            raise DataGoKrError(f"{service.name}: 응답에 body.totalCount가 없다")
        items = body.get("items")
        if items in (None, ""):
            items = []
        if not isinstance(items, list):
            raise DataGoKrError(f"{service.name}: items가 목록이 아니다 ({type(items).__name__})")
        return ApiPage(
            service=service.name,
            page_no=int(body.get("pageNo", page_no)),
            num_of_rows=int(body.get("numOfRows", num_of_rows)),
            total_count=int(body["totalCount"]),
            items=items,
        )
