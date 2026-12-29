"""MCP 서버 통합 테스트: MCP 클라이언트를 서버 객체에 직접 연결한다 (ADR-046). 실제 모델 없음."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import threading

import anyio
import pytest
from mcp import Client

from flipfact import config
from flipfact.mcp_server import server as server_module
from flipfact.mcp_server.server import build_server
from flipfact.mcp_server.tools import FlipFactTools
from test_mcp_tools import TEXT, deps, tools  # noqa: F401  (fixture)
from test_service_ingredients import db_path  # noqa: F401  (fixture)


def session(server, work):  # type: ignore[no-untyped-def]
    async def run():  # type: ignore[no-untyped-def]
        async with Client(server) as client:
            return await work(client)

    return anyio.run(run)


def test_the_client_sees_six_tools_and_the_ingredient_resource(tools: FlipFactTools) -> None:  # noqa: F811
    async def work(client):  # type: ignore[no-untyped-def]
        return (
            await client.list_tools(),
            await client.list_resource_templates(),
        )

    listed, templates = session(build_server(lambda: tools), work)

    assert {t.name for t in listed.tools} == {
        "normalize_ingredients",
        "check_regulations",
        "search_ingredient_knowledge",
        "check_routine",
        "compare_products",
        "check_recall",
    }
    assert [t.uri_template for t in templates.resource_templates] == [
        "ingredient://{ingredient_id}"
    ]
    for tool in listed.tools:  # 호출하는 LLM이 원래 질문을 넘기게 설명에 적는다
        assert "question" in tool.description or tool.name == "search_ingredient_knowledge"


def test_calling_check_regulations_returns_sources_and_the_guard_notice(tools) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async def work(client):  # type: ignore[no-untyped-def]
        return await client.call_tool(
            "check_regulations",
            {"text": TEXT, "question": "임신 중 괜찮아?", "allergies": ["알수없음"]},
        )

    result = session(build_server(lambda: tools), work)

    assert not result.is_error
    body = result.structured_content
    assert body["medical_notice"] and body["allergies"][0]["status"] == "unrecognized"
    assert body["ingredients"][2]["violations"][0]["source_id"] == "고시 별표 1 #1"


def test_routine_tool_accepts_products_as_json(tools) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    products = [
        {"id": "a", "name": "토너", "product_type": "leave_on_skin", "ingredients": ["정제수"]}
    ]

    async def work(client):  # type: ignore[no-untyped-def]
        return await client.call_tool("check_routine", {"products": products})

    result = session(build_server(lambda: tools), work)

    assert not result.is_error and result.structured_content["report"]["rule_count"] == 7


def test_the_resource_reads_one_ingredient(tools) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async def work(client):  # type: ignore[no-untyped-def]
        return await client.read_resource("ingredient://i1")

    result = session(build_server(lambda: tools), work)

    assert json.loads(result.contents[0].text)["regulation"][0]["source_id"]


def test_input_errors_reach_the_model_as_a_message(tools) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async def work(client):  # type: ignore[no-untyped-def]
        return await client.call_tool("check_regulations", {"text": " "})

    result = session(build_server(lambda: tools), work)

    assert result.is_error and "비어" in result.content[0].text


def test_tools_load_once_and_preload_does_not_block_the_handshake(tools) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    release, calls = threading.Event(), []

    def slow_load() -> FlipFactTools:
        calls.append(1)
        assert release.wait(10)
        return tools

    async def work(client):  # type: ignore[no-untyped-def]
        listed = await client.list_tools()  # 로딩이 끝나기 전에도 목록은 온다
        release.set()
        first = await client.call_tool("normalize_ingredients", {"text": "정제수"})
        second = await client.call_tool("normalize_ingredients", {"text": "정제수"})
        return listed, first, second

    listed, first, second = session(build_server(slow_load, preload=True), work)

    assert listed.tools and not first.is_error and not second.is_error
    assert len(calls) == 1


def test_each_tool_call_logs_name_pid_and_time_but_no_input(tools, caplog) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    secret = "비밀성분이름"

    async def work(client):  # type: ignore[no-untyped-def]
        await client.call_tool("check_regulations", {"text": secret, "question": "내 비밀 질문"})
        await client.call_tool("check_regulations", {"text": " "})  # 입력 오류도 한 줄

    with caplog.at_level(logging.INFO, logger="flipfact.mcp"):
        session(build_server(lambda: tools), work)

    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("도구 ")]
    pid = f"pid={os.getpid()}"
    assert len(lines) == 2
    assert all(line.startswith("도구 check_regulations ") and pid in line for line in lines)
    assert all(re.search(r"\d+\.\d\d초", line) for line in lines)
    assert lines[0].endswith("ok") and lines[1].endswith("error")
    everything = "\n".join(r.getMessage() for r in caplog.records)
    assert secret not in everything and "비밀 질문" not in everything


@pytest.mark.parametrize(
    ("value", "expected"), [(None, True), ("", True), ("off", False), ("0", False), ("on", True)]
)
def test_preload_is_on_unless_the_environment_turns_it_off(monkeypatch, value, expected) -> None:  # type: ignore[no-untyped-def]
    seen: dict[str, object] = {}

    class Fake:
        def run(self, transport: str) -> None:
            seen["transport"] = transport

    def fake_build(load, *, preload=False):  # type: ignore[no-untyped-def]
        seen["preload"] = preload
        return Fake()

    monkeypatch.delenv("FLIPFACT_MCP_PRELOAD", raising=False)
    if value is not None:
        monkeypatch.setenv("FLIPFACT_MCP_PRELOAD", value)
    monkeypatch.setattr(
        config.Settings, "model_config", {**config.Settings.model_config, "env_file": None}
    )
    monkeypatch.setattr(server_module, "build_server", fake_build)
    monkeypatch.setattr(server_module.sys, "stderr", io.TextIOWrapper(io.BytesIO()))
    config.get_settings.cache_clear()
    try:
        server_module.main()
    finally:
        config.get_settings.cache_clear()

    assert seen == {"preload": expected, "transport": "stdio"}


def test_compare_tool_separates_common_and_one_sided(tools) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async def work(client):  # type: ignore[no-untyped-def]
        return await client.call_tool(
            "compare_products",
            {"text_a": TEXT, "text_b": "페녹시에탄올", "question": "임신 중인데 뭐가 달라?"},
        )

    result = session(build_server(lambda: tools), work)

    assert not result.is_error
    body = result.structured_content
    assert [i["name"] for i in body["common"]] == ["페녹시에탄올"]
    assert [i["name"] for i in body["only_a"]] == ["메탄올"]
    assert body["uncompared_a"] == ["정제수"]  # 식별 못 한 이름은 한쪽에만 있다고 하지 않는다
    assert not body["only_b"]
    assert body["flagged_a"][0]["violations"][0]["source_id"]
    assert body["medical_notice"] and body["disclaimer"] and body["data"]["notice_no"]


def test_recall_tool_states_the_scope_even_without_a_match(tools) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    async def work(client):  # type: ignore[no-untyped-def]
        return await client.call_tool("check_recall", {"product_name": "가상 수분 크림"})

    result = session(build_server(lambda: tools), work)

    assert not result.is_error
    body = result.structured_content
    assert body["available"] is False and body["result"] is None  # 회수 데이터를 주지 않은 도구
    assert "데이터가 없어" in body["message"] and "안전하다는 뜻이 아닙니다" in body["scope"]
