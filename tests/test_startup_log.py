"""시작 로그 `[startup]` 한 줄 테스트 (Phase 07 U8). 시계·메모리·출력은 가짜, 모델·네트워크 없음.

원칙: 고정된 칸(데이터 준비 결과, 시간 3개, 메모리)만 남긴다. 입력 내용·비밀 값·경로는 넣지 않는다.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from flipfact import config
from flipfact.observability.startup import (
    StartupTimer,
    format_startup_line,
    read_memory_mb,
)

STATUS_SAMPLE = """Name:\tpython
VmPeak:\t 4000000 kB
VmHWM:\t 1992294 kB
VmRSS:\t 1468006 kB
Threads:\t12
"""


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def finished_line(**overrides) -> str:  # type: ignore[no-untyped-def]
    clock = FakeClock()
    lines: list[str] = []
    timer = StartupTimer(clock=clock)
    with timer.phase("data"):
        clock.advance(38.24)
    with timer.phase("model"):
        clock.advance(12.06)
    clock.advance(0.5)  # 두 단계 밖의 나머지도 전체 시간에는 들어간다
    timer.finish(
        "installed",
        echo=lines.append,
        memory=overrides.get("memory", lambda: (1433.5, 1945.8)),
    )
    assert len(lines) == 1
    return lines[0]


def test_the_line_has_the_prefix_and_every_field_once() -> None:
    line = finished_line()

    assert line.startswith(config.STARTUP_LOG_PREFIX)
    assert config.STARTUP_LOG_PREFIX == "[startup] "
    fields = dict(part.split("=") for part in line.removeprefix("[startup] ").split(" "))
    assert list(fields) == ["data", "data_s", "model_s", "total_s", "rss_mb", "peak_mb"]


def test_the_times_come_from_the_phases_and_the_whole_run() -> None:
    line = finished_line()

    assert "data=installed" in line
    assert "data_s=38.2" in line
    assert "model_s=12.1" in line
    assert "total_s=50.8" in line  # 38.24 + 12.06 + 0.5


def test_memory_is_shown_in_whole_megabytes() -> None:
    line = finished_line()

    assert "rss_mb=1434" in line and "peak_mb=1946" in line


def test_unreadable_memory_is_shown_as_na_and_never_stops_the_start() -> None:
    line = finished_line(memory=lambda: (None, None))

    assert "rss_mb=n/a" in line and "peak_mb=n/a" in line


def test_a_failing_memory_reader_does_not_break_the_log() -> None:
    def broken() -> tuple[float | None, float | None]:
        raise OSError("no /proc")

    line = finished_line(memory=broken)

    assert "rss_mb=n/a" in line and "data_s=38.2" in line


def test_a_phase_that_never_ran_is_na() -> None:
    clock = FakeClock()
    lines: list[str] = []
    timer = StartupTimer(clock=clock)

    timer.finish("local", echo=lines.append, memory=lambda: (None, None))

    assert "data_s=n/a" in lines[0] and "model_s=n/a" in lines[0]


def test_a_failed_phase_still_records_its_time_then_raises() -> None:
    clock = FakeClock()
    timer = StartupTimer(clock=clock)

    with pytest.raises(RuntimeError), timer.phase("data"):
        clock.advance(3.0)
        raise RuntimeError("bundle mismatch")

    assert timer.seconds("data") == 3.0


def test_the_data_status_is_restricted_to_the_known_words() -> None:
    """상태 칸에 임의의 글자(경로·오류 문구)가 들어가지 못한다."""
    assert format_startup_line("installed", None, None, 1.0, None, None).startswith(
        "[startup] data=installed"
    )
    for bad in ("C:/Users/x/secret", "installed token=abc", ""):
        assert "data=unknown" in format_startup_line(bad, None, None, 1.0, None, None)


def test_the_line_never_contains_paths_or_free_text() -> None:
    line = finished_line()

    assert re.fullmatch(r"\[startup\] data=[a-z]+( [a-z_]+=[0-9a-z./]+){5}", line)


def test_memory_is_read_from_the_proc_status_text() -> None:
    assert read_memory_mb(STATUS_SAMPLE) == (
        pytest.approx(1433.6, abs=0.05),
        pytest.approx(1945.6, abs=0.05),
    )


def test_memory_lines_missing_from_the_text_are_none() -> None:
    assert read_memory_mb("Name:\tpython\n") == (None, None)
    assert read_memory_mb("VmRSS:\t garbage kB\n") == (None, None)


def test_without_proc_status_memory_is_none(tmp_path: Path) -> None:
    assert read_memory_mb(None, status_path=tmp_path / "missing") == (None, None)


# --- 실제 조립(build_runtime)이 줄을 한 번만 남긴다 ---


class _FakeReader:
    def __init__(self, *args: object) -> None:
        pass

    def data_info(self) -> None:
        return None


def _patch_runtime(monkeypatch: pytest.MonkeyPatch, prepare) -> None:  # type: ignore[no-untyped-def]
    from types import SimpleNamespace

    import flipfact.api.runtime as rt

    settings = SimpleNamespace(
        llm_model=config.DEV_LLM_MODEL,
        llm_judge_model=config.DEV_LLM_MODEL,
        anthropic_api_key=None,
        cost_ledger="off",
    )
    monkeypatch.setattr(rt.config, "get_settings", lambda: settings)
    monkeypatch.setattr(rt, "prepare_data", prepare)
    monkeypatch.setattr(
        rt,
        "build_agent_deps",
        lambda *a: SimpleNamespace(checker=None, normalizer=None, same_ingredient=None),
    )
    monkeypatch.setattr(rt, "SqliteIngredientReader", _FakeReader)
    monkeypatch.setattr(rt, "make_service_factory", lambda *a, **k: None)
    monkeypatch.setattr(rt, "make_plain_service", lambda base: None)


def test_build_runtime_prints_one_startup_line_with_the_data_result(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import flipfact.api.runtime as rt

    _patch_runtime(monkeypatch, lambda settings: "already")

    rt.build_runtime()

    startup = [x for x in capsys.readouterr().out.splitlines() if x.startswith("[startup]")]
    assert len(startup) == 1
    assert "data=already" in startup[0]
    assert re.search(r"data_s=\d", startup[0]) and re.search(r"model_s=\d", startup[0])


def test_no_startup_line_when_the_data_bundle_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import flipfact.api.runtime as rt
    from flipfact.deploy.install import BundleError

    def failing(settings):  # type: ignore[no-untyped-def]
        raise BundleError("해시가 다르다")

    _patch_runtime(monkeypatch, failing)

    with pytest.raises(BundleError):
        rt.build_runtime()

    assert "[startup]" not in capsys.readouterr().out
