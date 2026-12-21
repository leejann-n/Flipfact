"""Streamlit secrets를 환경 변수로 옮기는 다리. 허용한 키만, 이미 있는 값은 덮어쓰지 않는다."""

from flipfact.ui.secrets import BRIDGED_KEYS, export_secrets_to_env


def test_allowed_keys_are_copied_into_the_environment() -> None:
    env: dict[str, str] = {}

    names = export_secrets_to_env(
        {"ANTHROPIC_API_KEY": "k", "FLIPFACT_BUNDLE_REPO": "o/r", "FLIPFACT_BUNDLE_TOKEN": "t"}, env
    )

    assert env == {
        "ANTHROPIC_API_KEY": "k",
        "FLIPFACT_BUNDLE_REPO": "o/r",
        "FLIPFACT_BUNDLE_TOKEN": "t",
    }
    assert sorted(names) == sorted(BRIDGED_KEYS)


def test_an_existing_environment_value_wins() -> None:
    env = {"ANTHROPIC_API_KEY": "from-env"}

    names = export_secrets_to_env({"ANTHROPIC_API_KEY": "from-secrets"}, env)

    assert env["ANTHROPIC_API_KEY"] == "from-env" and names == []


def test_other_keys_and_non_text_values_are_ignored() -> None:
    env: dict[str, str] = {}

    export_secrets_to_env(
        {"SOMETHING_ELSE": "x", "ANTHROPIC_API_KEY": 123, "general": {"a": "b"}}, env
    )

    assert env == {}


def test_empty_values_are_not_copied() -> None:
    env: dict[str, str] = {}

    export_secrets_to_env({"FLIPFACT_BUNDLE_TOKEN": ""}, env)

    assert env == {}


def test_returned_names_never_contain_values() -> None:
    names = export_secrets_to_env({"ANTHROPIC_API_KEY": "sk-very-secret"}, {})

    assert "sk-very-secret" not in " ".join(names)
