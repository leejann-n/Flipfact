"""화장대 검사 서비스와 `POST /wardrobe/check` (ADR-045). 실제 모델·호출 없음."""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flipfact import config
from flipfact.api.main import create_app
from flipfact.clients.flipfact_api import FlipFactApiClient
from flipfact.personalize.wardrobe import Product, ProductType, Wardrobe, export_wardrobe
from flipfact.service.models import Profile
from flipfact.service.wardrobe import build_wardrobe_service
from test_api import make_client, make_db
from test_routine_checker import NameMatcher


def product(pid: str, kind: str, *ingredients: str, **kwargs) -> Product:  # type: ignore[no-untyped-def]
    base = {"id": pid, "name": f"제품{pid}", "slots": ["am"]}
    return Product(product_type=ProductType(kind), ingredients=list(ingredients), **(base | kwargs))


class Matcher(NameMatcher):
    """`모름`으로 시작하는 이름은 못 찾는다."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def match(self, raw, alternatives=()):  # type: ignore[no-untyped-def]
        self.calls.append(raw)
        result = super().match(raw, alternatives)
        if raw.startswith("모름"):
            return result.model_copy(update={"ingredient_id": None, "stage": "none"})
        return result


def service(matcher=None):  # type: ignore[no-untyped-def]
    return build_wardrobe_service(matcher or Matcher(), lambda a, b: a == b)


WARDROBE = Wardrobe(
    profile=Profile(pregnant_or_nursing=True, allergies=["리모넨", "  "]),
    products=[
        product("a", "leave_on_skin", "글라이콜릭애씨드", "모름1", "리모넨", reaction="trouble"),
        product("b", "leave_on_skin", "아스코빅애씨드", "레티놀", "리모넨", reaction="trouble"),
        product("c", "other", "정제수", reaction="ok"),
    ],
)


def test_report_combines_rules_myths_reaction_and_profile() -> None:
    report = service().check(WARDROBE)

    assert {n.rule_id for n in report.routine} == {"aha_sunscreen", "retinol_exfoliation"}
    assert "vitamin_c_retinol" in {m.myth_id for m in report.myths}
    assert report.rule_count == 7
    assert [c.name for c in report.reaction.candidates] == ["리모넨"]
    assert report.unidentified == {"a": 1}
    notes = "\n".join(report.profile_notes)
    assert "임신" in notes and "제품a, 제품b" in notes


def test_each_name_is_matched_once_per_check() -> None:
    matcher = Matcher()
    service(matcher).check(WARDROBE)
    assert len(matcher.calls) == len(set(matcher.calls))


def test_empty_wardrobe() -> None:
    report = service().check(Wardrobe())
    assert report.routine == [] and report.myths == [] and report.profile_notes == []


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    http, _ = make_client(tmp_path, make_db(tmp_path / "t.sqlite"))
    runtime = http.app.state.runtime
    runtime.wardrobe = service()
    return TestClient(create_app(runtime))


def post(client: TestClient, body: str):  # type: ignore[no-untyped-def]
    return client.post(
        "/wardrobe/check", content=body, headers={"content-type": "application/json"}
    )


def test_endpoint_matches_direct_call(client: TestClient) -> None:
    remote = FlipFactApiClient("http://api.test", http=client).check_wardrobe(WARDROBE)
    assert remote == service().check(WARDROBE)


def test_endpoint_writes_nothing(
    client: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    before = sorted(tmp_path.rglob("*"))
    with caplog.at_level(logging.DEBUG):
        assert post(client, export_wardrobe(WARDROBE)).status_code == 200
    assert sorted(tmp_path.rglob("*")) == before
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "리모넨" not in logged and "레티놀" not in logged


def test_endpoint_rejects_over_limit_without_echo(client: TestClient) -> None:
    body = export_wardrobe(WARDROBE).replace('"leave_on_skin"', '"비밀유형"')
    response = post(client, body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_wardrobe"
    assert "비밀유형" not in response.text


def test_endpoint_rejects_large_body(client: TestClient) -> None:
    response = post(client, " " * (config.WARDROBE_MAX_FILE_BYTES + 1))
    assert response.status_code == 413
