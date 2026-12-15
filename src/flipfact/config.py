"""환경 설정.

`.env`와 환경변수를 타입이 있는 `Settings` 객체로 읽는다.
값이 잘못되면(예: 모르는 LLM provider) 실행 시작 시점에 바로 에러가 난다.
비밀 키는 `SecretStr`이라 repr·로그에 노출되지 않는다.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProviderName = Literal["anthropic", "openai"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # `.env.example`처럼 `KEY=`로 비워 둔 값은 설정하지 않은 것(기본값)으로 본다.
        env_ignore_empty=True,
        extra="ignore",
    )

    # LLM (모델명은 코드가 아니라 .env에서 주입한다)
    llm_provider: LLMProviderName = "anthropic"
    llm_model: str = "claude-sonnet-5-5"
    llm_judge_model: str = "claude-sonnet-5-5"
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None

    # 임베딩 (provider 종류와 모델은 Phase 02에서 정한다)
    embedding_provider: str = "openai"
    embedding_model: str | None = None

    # 공공데이터포털
    data_go_kr_service_key: SecretStr | None = None

    # 관측성
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    # 경로
    sqlite_path: Path = Path("data/processed/flipfact.db")
    chroma_dir: Path = Path("data/processed/chroma")


@lru_cache
def get_settings() -> Settings:
    """프로세스 안에서 한 번만 읽은 설정을 돌려준다. 테스트에서는 `cache_clear()`로 비운다."""
    return Settings()
