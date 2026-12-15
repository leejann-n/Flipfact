"""공공데이터포털 클라이언트 테스트. 실제 네트워크 없이 httpx.MockTransport로 검증한다."""

import json
import traceback
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from flipfact.clients.data_go_kr import (
    INGREDIENTS,
    REGULATIONS,
    DataGoKrApiError,
    DataGoKrClient,
    DataGoKrError,
)

KEY = "test-key-0123456789abcdef"
SNAPSHOT = date(2026, 12, 15)


def body(items: list[dict[str, Any]], total: int, page_no: int = 1, rows: int = 500) -> str:
    return json.dumps(
        {
            "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
            "body": {"pageNo": page_no, "totalCount": total, "numOfRows": rows, "items": items},
        },
        ensure_ascii=False,
    )


class Server:
    """요청을 기록하고, 준비한 응답을 순서대로 돌려주는 가짜 서버."""

    def __init__(self, handler: Callable[[httpx.Request, int], httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request, len(self.requests))


def make_client(
    tmp_path: Path, handler: Callable[[httpx.Request, int], httpx.Response]
) -> tuple[DataGoKrClient, Server, list[float]]:
    server = Server(handler)
    sleeps: list[float] = []
    client = DataGoKrClient(
        SecretStr(KEY),
        raw_dir=tmp_path,
        snapshot_date=SNAPSHOT,
        transport=httpx.MockTransport(server),
        max_retries=3,
        backoff_seconds=1.0,
        sleep=sleeps.append,
    )
    return client, server, sleeps


def ok(items: list[dict[str, Any]], total: int | None = None, **kw: int) -> httpx.Response:
    return httpx.Response(200, text=body(items, len(items) if total is None else total, **kw))


# ---- fetch_page ---------------------------------------------------------------------------


def test_fetch_page_sends_expected_request_and_parses(tmp_path: Path) -> None:
    client, server, _ = make_client(tmp_path, lambda r, n: ok([{"INGR_KOR_NAME": "글리세린"}], 64))

    page = client.fetch_page(INGREDIENTS, 2, 100, INGR_KOR_NAME="글리세린")

    request = server.requests[0]
    assert request.url.path == (
        "/1471000/CsmtcsIngdCpntInfoService01/getCsmtcsIngdCpntInfoService01"
    )
    params = dict(request.url.params)
    assert params["serviceKey"] == KEY
    assert params["type"] == "json"
    assert params["pageNo"] == "2"
    assert params["numOfRows"] == "100"
    assert params["INGR_KOR_NAME"] == "글리세린"
    assert page.total_count == 64
    assert page.items == [{"INGR_KOR_NAME": "글리세린"}]
    assert page.service == "ingredients"


@pytest.mark.parametrize("size", [0, 501])
def test_fetch_page_rejects_invalid_page_size(tmp_path: Path, size: int) -> None:
    client, server, _ = make_client(tmp_path, lambda r, n: ok([]))

    with pytest.raises(ValueError):
        client.fetch_page(INGREDIENTS, 1, size)

    assert server.requests == []


def test_fetch_page_rejects_invalid_page_number(tmp_path: Path) -> None:
    client, _, _ = make_client(tmp_path, lambda r, n: ok([]))

    with pytest.raises(ValueError):
        client.fetch_page(INGREDIENTS, 0, 10)


def test_api_error_code_in_http_200_raises_without_retry(tmp_path: Path) -> None:
    """에러가 HTTP 200으로 오는 경우: resultCode가 00이 아니면 실패이고, 재시도하지 않는다."""
    error_body = json.dumps(
        {"header": {"resultCode": "11", "resultMsg": "NO MANDATORY REQUEST PARAMETERS ERROR!"}}
    )
    client, server, sleeps = make_client(
        tmp_path, lambda r, n: httpx.Response(200, text=error_body)
    )

    with pytest.raises(DataGoKrApiError) as info:
        client.fetch_page(INGREDIENTS, 1, 10)

    assert info.value.code == "11"
    assert "MANDATORY" in info.value.message
    assert len(server.requests) == 1
    assert sleeps == []


def test_non_json_body_raises_api_error(tmp_path: Path) -> None:
    """게이트웨이 단계 에러는 JSON이 아닐 수 있다고 보고 방어한다."""
    client, _, _ = make_client(
        tmp_path,
        lambda r, n: httpx.Response(
            200, text="<OpenAPI_ServiceResponse>ERROR</OpenAPI_ServiceResponse>"
        ),
    )

    with pytest.raises(DataGoKrApiError):
        client.fetch_page(INGREDIENTS, 1, 10)


@pytest.mark.parametrize("items_value", [None, "", []])
def test_empty_items_variants_become_empty_list(tmp_path: Path, items_value: Any) -> None:
    payload = {
        "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
        "body": {"pageNo": 1, "totalCount": 0, "numOfRows": 10, "items": items_value},
    }
    client, _, _ = make_client(tmp_path, lambda r, n: httpx.Response(200, text=json.dumps(payload)))

    assert client.fetch_page(INGREDIENTS, 1, 10).items == []


def test_missing_items_key_becomes_empty_list(tmp_path: Path) -> None:
    payload = {
        "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
        "body": {"pageNo": 1, "totalCount": 0, "numOfRows": 10},
    }
    client, _, _ = make_client(tmp_path, lambda r, n: httpx.Response(200, text=json.dumps(payload)))

    assert client.fetch_page(INGREDIENTS, 1, 10).items == []


# ---- 재시도 -------------------------------------------------------------------------------


def test_retries_on_server_error_with_exponential_backoff(tmp_path: Path) -> None:
    def handler(request: httpx.Request, n: int) -> httpx.Response:
        return httpx.Response(500) if n <= 2 else ok([{"a": 1}])

    client, server, sleeps = make_client(tmp_path, handler)

    page = client.fetch_page(INGREDIENTS, 1, 10)

    assert page.items == [{"a": 1}]
    assert len(server.requests) == 3
    assert sleeps == [1.0, 2.0]


def test_gives_up_after_max_retries(tmp_path: Path) -> None:
    client, server, sleeps = make_client(tmp_path, lambda r, n: httpx.Response(503))

    with pytest.raises(DataGoKrError):
        client.fetch_page(INGREDIENTS, 1, 10)

    assert len(server.requests) == 4  # 처음 1회 + 재시도 3회
    assert sleeps == [1.0, 2.0, 4.0]


def test_retries_on_transport_error(tmp_path: Path) -> None:
    def handler(request: httpx.Request, n: int) -> httpx.Response:
        if n == 1:
            raise httpx.ConnectError("boom", request=request)
        return ok([{"a": 1}])

    client, server, sleeps = make_client(tmp_path, handler)

    assert client.fetch_page(INGREDIENTS, 1, 10).items == [{"a": 1}]
    assert len(server.requests) == 2
    assert sleeps == [1.0]


def test_client_error_status_is_not_retried(tmp_path: Path) -> None:
    client, server, _ = make_client(tmp_path, lambda r, n: httpx.Response(403))

    with pytest.raises(DataGoKrError):
        client.fetch_page(INGREDIENTS, 1, 10)

    assert len(server.requests) == 1


# ---- 키 노출 방지 -------------------------------------------------------------------------


def _all_text(exc: BaseException) -> str:
    return "".join(traceback.format_exception(exc)) + repr(exc) + str(exc)


@pytest.mark.parametrize(
    "handler",
    [
        lambda r, n: httpx.Response(503),
        lambda r, n: httpx.Response(403),
        lambda r, n: httpx.Response(200, text=f"not json, echo: {KEY}"),
        lambda r, n: (_ for _ in ()).throw(httpx.ConnectError("connect failed", request=r)),
    ],
    ids=["5xx", "4xx", "non-json-echo", "transport-error"],
)
def test_errors_never_contain_the_service_key(
    tmp_path: Path, handler: Callable[[httpx.Request, int], httpx.Response]
) -> None:
    client, _, _ = make_client(tmp_path, handler)

    with pytest.raises(DataGoKrError) as info:
        client.fetch_page(INGREDIENTS, 1, 10)

    assert KEY not in _all_text(info.value)


def test_api_error_message_with_key_echo_is_redacted(tmp_path: Path) -> None:
    echo = json.dumps({"header": {"resultCode": "30", "resultMsg": f"bad key {KEY}"}})
    client, _, _ = make_client(tmp_path, lambda r, n: httpx.Response(200, text=echo))

    with pytest.raises(DataGoKrApiError) as info:
        client.fetch_page(INGREDIENTS, 1, 10)

    assert KEY not in _all_text(info.value)


# ---- iter_pages: 전체 수집, 원본 저장, 캐시 -------------------------------------------------


def paged_handler(total: int, size: int) -> Callable[[httpx.Request, int], httpx.Response]:
    def handler(request: httpx.Request, n: int) -> httpx.Response:
        page_no = int(request.url.params["pageNo"])
        start = (page_no - 1) * size
        items = [{"i": i} for i in range(start, min(start + size, total))]
        return ok(items, total, page_no=page_no, rows=size)

    return handler


def test_iter_pages_fetches_every_page_and_saves_raw(tmp_path: Path) -> None:
    client, server, _ = make_client(tmp_path, paged_handler(1001, 500))

    pages = list(client.iter_pages(INGREDIENTS, 500))

    assert [len(p.items) for p in pages] == [500, 500, 1]
    assert len(server.requests) == 3
    folder = tmp_path / "20261215" / "ingredients"
    assert sorted(f.name for f in folder.iterdir()) == [
        "p0001_n500.json",
        "p0002_n500.json",
        "p0003_n500.json",
    ]
    saved = json.loads((folder / "p0003_n500.json").read_text(encoding="utf-8"))
    assert saved["body"]["items"] == [{"i": 1000}]


def test_second_run_reads_cache_without_network(tmp_path: Path) -> None:
    first, server1, _ = make_client(tmp_path, paged_handler(700, 500))
    expected = [p.items for p in first.iter_pages(REGULATIONS, 500)]

    second, server2, _ = make_client(tmp_path, paged_handler(700, 500))
    actual = [p.items for p in second.iter_pages(REGULATIONS, 500)]

    assert actual == expected
    assert len(server1.requests) == 2
    assert server2.requests == []


def test_zero_total_yields_one_empty_page(tmp_path: Path) -> None:
    client, server, _ = make_client(tmp_path, lambda r, n: ok([], 0, rows=500))

    pages = list(client.iter_pages(INGREDIENTS, 500))

    assert len(pages) == 1
    assert pages[0].items == []
    assert len(server.requests) == 1


def test_total_count_change_during_download_is_detected(tmp_path: Path) -> None:
    def handler(request: httpx.Request, n: int) -> httpx.Response:
        page_no = int(request.url.params["pageNo"])
        total = 1000 if page_no == 1 else 1005  # 수집 중 데이터가 갱신된 상황
        return ok([{"i": page_no}], total, page_no=page_no, rows=500)

    client, _, _ = make_client(tmp_path, handler)

    with pytest.raises(DataGoKrError, match="totalCount"):
        list(client.iter_pages(INGREDIENTS, 500))


def test_error_responses_are_not_cached(tmp_path: Path) -> None:
    error_body = json.dumps({"header": {"resultCode": "11", "resultMsg": "ERR"}})
    client, _, _ = make_client(tmp_path, lambda r, n: httpx.Response(200, text=error_body))

    with pytest.raises(DataGoKrApiError):
        list(client.iter_pages(INGREDIENTS, 500))

    folder = tmp_path / "20261215" / "ingredients"
    assert not folder.exists() or list(folder.iterdir()) == []


def test_saved_raw_file_has_key_redacted(tmp_path: Path) -> None:
    payload = json.dumps(
        {
            "header": {"resultCode": "00", "resultMsg": f"NORMAL SERVICE. {KEY}"},
            "body": {"pageNo": 1, "totalCount": 0, "numOfRows": 500, "items": []},
        }
    )
    client, _, _ = make_client(tmp_path, lambda r, n: httpx.Response(200, text=payload))

    list(client.iter_pages(INGREDIENTS, 500))

    saved = (tmp_path / "20261215" / "ingredients" / "p0001_n500.json").read_text(encoding="utf-8")
    assert KEY not in saved
    assert "<KEY>" in saved


# ---- 서비스 정의 --------------------------------------------------------------------------


def test_service_definitions_match_verified_endpoints() -> None:
    assert INGREDIENTS.url == (
        "https://apis.data.go.kr/1471000/CsmtcsIngdCpntInfoService01/getCsmtcsIngdCpntInfoService01"
    )
    assert REGULATIONS.url == (
        "https://apis.data.go.kr/1471000/CsmtcsReglMaterialInfoService/"
        "getCsmtcsReglMaterialInfoService"
    )
    assert INGREDIENTS.name != REGULATIONS.name
