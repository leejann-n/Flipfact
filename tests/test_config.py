"""설정 모듈 스모크 테스트.

실제 `.env`나 셸 환경변수의 영향을 받지 않도록 모든 테스트는 환경을 비우고 시작한다.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from flipfact.config import Settings, get_settings

ROOT = Path(__file__).resolve().parents[1]
ENV_KEYS = [
    "LLM_PROVIDER",
    "LLM_MODEL",
    "LLM_JUDGE_MODEL",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "EMBEDDING_PROVIDER",
    "EMBEDDING_MODEL",
    "DATA_GO_KR_SERVICE_KEY",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_HOST",
    "SQLITE_PATH",
    "CHROMA_DIR",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


def test_defaults_without_env() -> None:
    settings = Settings(_env_file=None)

    assert settings.llm_provider == "anthropic"
    assert settings.llm_model
    assert settings.anthropic_api_key is None
    assert settings.sqlite_path == Path("data/processed/flipfact.db")
    assert settings.chroma_dir == Path("data/processed/chroma")


def test_env_overrides_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_MODEL", "some-model")
    monkeypatch.setenv("SQLITE_PATH", "tmp/test.db")

    settings = Settings(_env_file=None)

    assert settings.llm_provider == "openai"
    assert settings.llm_model == "some-model"
    assert settings.sqlite_path == Path("tmp/test.db")


def test_invalid_provider_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "not-a-provider")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_empty_value_is_treated_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env.example`처럼 `KEY=`로 비워 둔 값은 설정하지 않은 것으로 본다."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("EMBEDDING_MODEL", "")

    settings = Settings(_env_file=None)

    assert settings.anthropic_api_key is None
    assert settings.embedding_model is None


def test_secrets_are_not_exposed_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-value")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "lf-secret-value")

    settings = Settings(_env_file=None)

    assert "sk-secret-value" not in repr(settings)
    assert "sk-secret-value" not in str(settings)
    assert "lf-secret-value" not in repr(settings)
    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-secret-value"


def test_env_example_is_loadable() -> None:
    """`.env.example`을 그대로 복사해도 설정이 로드되어야 한다 (인라인 주석 포함)."""
    settings = Settings(_env_file=ROOT / ".env.example")

    assert settings.llm_provider == "anthropic"
    assert settings.langfuse_host == "https://cloud.langfuse.com"
    assert settings.sqlite_path == Path("data/processed/flipfact.db")


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "first")
    first = get_settings()
    monkeypatch.setenv("LLM_MODEL", "second")

    assert get_settings() is first
    assert get_settings().llm_model == "first"
