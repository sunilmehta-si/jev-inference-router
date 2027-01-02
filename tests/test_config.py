import os
import re
from dataclasses import fields
from pathlib import Path

import dotenv
import pytest
from typesafe_sdk import AsyncTypeSafeClient, TypeSafeError

from jev_router import config
from jev_router.config import VARIABLES, ConfigError, Settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def env(monkeypatch):
    """Only the variables a test sets: no .env file, nothing from this shell."""
    monkeypatch.setattr(config, "load_dotenv", lambda: None)
    for variable in [*VARIABLES.values(), "TYPESAFE_LOG_LEVEL"]:
        monkeypatch.delenv(variable, raising=False)
    return lambda **values: [monkeypatch.setenv(k, v) for k, v in values.items()]


def test_unset_and_blank_variables_mean_the_defaults(env):
    env(LLM_MODEL="", ROUTE_CONFIDENCE_MIN="  ")
    assert Settings.from_env() == Settings()


def test_every_setting_has_a_variable():
    assert set(VARIABLES) == {f.name for f in fields(Settings)}


def test_values_are_read_with_their_types(env):
    env(
        ROUTE_CONFIDENCE_MIN="0.7",
        ROUTER_MAX_ACTIVE="9",
        LLM_BASE_URL="http://gateway:8000/v1/",
        ROUTER_API_KEY=" key-with-a-space-around-it \n",
    )
    settings = Settings.from_env()
    assert (settings.confidence_min, settings.max_active) == (0.7, 9)
    assert settings.llm_url == "http://gateway:8000/v1"
    assert settings.router_key == "key-with-a-space-around-it"


def test_a_blank_key_does_not_count_as_a_key_in_live_mode(env):
    env(ROUTER_MODE="live", TYPESAFE_API_KEY="t" * 24, ROUTER_API_KEY="   ")
    with pytest.raises(ConfigError, match="Live mode requires"):
        Settings.from_env()


def test_every_problem_is_named_at_once_and_no_value_is_shown(env):
    env(
        ROUTER_MODE="prod-secret",
        ROUTE_CONFIDENCE_MIN="high-secret",
        ROUTE_RELEVANCE_MIN="2.5",
        ROUTER_MAX_ACTIVE="0",
        REQUEST_TIMEOUT_SECONDS="nan",
        LLM_BASE_URL="gateway-secret:8000",
    )
    with pytest.raises(ConfigError) as error:
        Settings.from_env()
    for variable in (
        "ROUTER_MODE",
        "ROUTE_CONFIDENCE_MIN",
        "ROUTE_RELEVANCE_MIN",
        "ROUTER_MAX_ACTIVE",
        "REQUEST_TIMEOUT_SECONDS",
        "LLM_BASE_URL",
    ):
        assert variable in str(error.value)
    assert "secret" not in str(error.value)


def test_the_example_file_names_only_real_variables_with_their_defaults():
    defaults = {VARIABLES[f.name]: f.default for f in fields(Settings)}
    lines = re.findall(r"^([A-Z_]+)=(.*)$", (ROOT / ".env.example").read_text(), re.M)
    assert lines
    for variable, value in lines:
        if variable != "TYPESAFE_LOG_LEVEL":
            default = defaults[variable]
            assert value == (f"{default:g}" if isinstance(default, float) else default), variable


def test_the_documentation_has_every_setting_with_its_default():
    page = (ROOT / "docs/configuration.md").read_text()
    documented = dict(re.findall(r"^\| `([A-Z_]+)` \| (\S+) \|", page, re.M))
    for field in fields(Settings):
        default = f"`{field.default:g}`" if isinstance(field.default, float) else field.default
        default = default if str(default).startswith("`") else f"`{default}`"
        expected = default if field.default != "" else "none"
        assert documented.pop(VARIABLES[field.name]) == expected, field.name
    assert not documented, "settings that do not exist"


@pytest.mark.parametrize(("decision", "whole"), [("45", "45"), ("60", "45"), ("10", "8")])
def test_a_decision_may_not_take_as_long_as_the_whole_answer(env, decision, whole):
    env(DECISION_TIMEOUT_SECONDS=decision, REQUEST_TIMEOUT_SECONDS=whole)
    with pytest.raises(ConfigError, match="less than REQUEST_TIMEOUT_SECONDS"):
        Settings.from_env()


def test_a_decision_shorter_than_the_whole_answer_is_fine(env):
    env(DECISION_TIMEOUT_SECONDS="44.5", REQUEST_TIMEOUT_SECONDS="45")
    assert Settings.from_env().decision_timeout == 44.5


@pytest.mark.parametrize(
    "url",
    ["http://gateway:8000/v1?api-version=1", "http://gateway:8000/v1?", "http://gateway/v1#x"],
)
def test_a_gateway_address_with_a_query_or_a_fragment_is_refused(env, url):
    """/chat/completions and /models are added at its end, where they would not be a path."""
    env(LLM_BASE_URL=url)
    with pytest.raises(ConfigError, match="LLM_BASE_URL must not have a query or a fragment"):
        Settings.from_env()


@pytest.mark.parametrize(
    "url", ["http://[::1/v1", "http://gateway:80a0/v1", "http://gateway:80000/v1"]
)
def test_a_gateway_address_with_a_broken_host_or_port_is_named_like_any_other_mistake(env, url):
    """An unclosed bracket ended `check` in a traceback, and a port that is no port passed it:
    the router then answered 500 to every question and every readiness probe."""
    env(LLM_BASE_URL=url, ROUTER_MODE="prod")
    with pytest.raises(ConfigError, match="LLM_BASE_URL must be an http:// or https://") as error:
        Settings.from_env()
    assert "ROUTER_MODE" in str(error.value), "the other mistakes are still named"


@pytest.mark.parametrize("url", ["http://[::1]:8000/v1", "https://gateway/v1", "http://gateway:80"])
def test_a_gateway_address_with_a_port_or_without_one_is_fine(env, url):
    env(LLM_BASE_URL=url)
    assert Settings.from_env().llm_url == url


@pytest.mark.parametrize(
    "key", ["your key here", "ts_live_ключ" + "x" * 20, "ts_live\tx" + "x" * 20]
)
def test_a_typesafe_key_that_the_sdk_refuses_is_a_configuration_mistake(env, key):
    """`check` called it valid, and the router then ended in the SDK's traceback at its start."""
    env(ROUTER_MODE="live", TYPESAFE_API_KEY=key, ROUTER_API_KEY="r" * 24)
    with pytest.raises(ConfigError, match="TYPESAFE_API_KEY must be") as error:
        Settings.from_env()
    assert key not in str(error.value)
    with pytest.raises(TypeSafeError):
        AsyncTypeSafeClient(api_key=key)  # the SDK's own rule, and no stricter one
    env(ROUTER_MODE="demo")
    assert Settings.from_env().typesafe_key == key, "demo mode never sends it"


@pytest.mark.parametrize("mode", ["demo", "live"])
@pytest.mark.parametrize("key", ["ключ" * 6, "clé" * 8, "r" * 24 + "\udcff", "r" * 24 + "\n" + "r"])
def test_a_router_key_that_no_caller_can_send_is_a_configuration_mistake(env, mode, key):
    """`check` called it valid, and every caller with the right key then got a 401: a header is
    read as Latin-1, so the UTF-8 bytes of the key were compared with something else."""
    env(ROUTER_MODE=mode, TYPESAFE_API_KEY="t" * 24, ROUTER_API_KEY=key)
    with pytest.raises(ConfigError, match="ROUTER_API_KEY must be printable ASCII") as error:
        Settings.from_env()
    assert key not in str(error.value)


@pytest.mark.parametrize("key", ["ключ" * 6, "g" * 24 + "\n" + "g"])
def test_a_gateway_key_that_cannot_be_sent_is_a_configuration_mistake(env, key):
    """`check` called it valid. /readyz then answered 500, and each question was told that the
    model's answer could not be read, though nothing had been sent to it."""
    live = {"ROUTER_MODE": "live", "TYPESAFE_API_KEY": "t" * 24, "ROUTER_API_KEY": "r" * 24}
    env(**live, LLM_API_KEY=key)
    with pytest.raises(ConfigError, match="LLM_API_KEY must be printable ASCII") as error:
        Settings.from_env()
    assert key not in str(error.value)
    env(ROUTER_MODE="demo")
    assert Settings.from_env().llm_key == key, "demo mode never sends it"


@pytest.mark.parametrize(
    "url", ["http://10.0.0.300:8000/v1", "http://gate\x01way/v1", "http://☃.example/v1"]
)
def test_a_gateway_address_that_the_client_refuses_is_a_configuration_mistake(env, url):
    """The client's error for these is not one of its request errors, so it was not caught:
    /readyz and every question were a 500."""
    env(LLM_BASE_URL=url)
    with pytest.raises(ConfigError, match="LLM_BASE_URL must be an http:// or https://"):
        Settings.from_env()


@pytest.mark.parametrize("url", ["http://my_gateway:8000/v1", "http://bücher.example/v1"])
def test_a_gateway_address_that_the_client_takes_is_fine(env, url):
    env(LLM_BASE_URL=url)
    assert Settings.from_env().llm_url == url


@pytest.mark.parametrize("kind", ["utf-16", "latin-1", "unreadable"])
def test_an_env_file_that_cannot_be_read_is_a_configuration_mistake(
    env, monkeypatch, tmp_path, kind
):
    """PowerShell's > writes UTF-16: `check` and the start ended in a UnicodeDecodeError."""
    file = tmp_path / ".env"
    file.write_bytes("# clé\nROUTER_MODE=demo\n".encode("utf-8" if kind == "unreadable" else kind))
    if kind == "unreadable":
        file.chmod(0)
        if os.access(file, os.R_OK):
            pytest.skip("root reads every file")
    monkeypatch.setattr(config, "load_dotenv", lambda: dotenv.load_dotenv(file))
    with pytest.raises(ConfigError, match=r"\.env (must be UTF-8 text|cannot be read: Perm)"):
        Settings.from_env()


LIVE = {"ROUTER_MODE": "live", "TYPESAFE_API_KEY": "t" * 24, "ROUTER_API_KEY": "r" * 24}


@pytest.mark.parametrize("login", ["user", "user:made-up", ":made-up"])
def test_a_login_in_the_gateway_address_beside_a_key_is_refused(env, login):
    """Both go into the Authorization header. The client puts the login there last, so LLM_API_KEY
    was never sent, and every question was told that the gateway did not accept it."""
    env(**LIVE, LLM_BASE_URL=f"http://{login}@gateway/v1", LLM_API_KEY="g" * 24)
    with pytest.raises(ConfigError, match="LLM_BASE_URL must not have a login") as error:
        Settings.from_env()
    assert "made-up" not in str(error.value)
    env(LLM_API_KEY="")
    assert login in Settings.from_env().llm_url, "a proxy's login alone is sent"


def test_a_missing_key_does_not_hide_another_one_that_is_wrong(env):
    """A new .env with the placeholder still in it and no router key took two rounds to mend."""
    env(ROUTER_MODE="live", TYPESAFE_API_KEY="your key here", ROUTER_API_KEY="")
    with pytest.raises(ConfigError, match="Live mode requires .*; TYPESAFE_API_KEY must be"):
        Settings.from_env()
    env(TYPESAFE_API_KEY="")
    with pytest.raises(ConfigError) as error:
        Settings.from_env()
    assert str(error.value) == "Live mode requires TYPESAFE_API_KEY and ROUTER_API_KEY"


@pytest.mark.parametrize("quote", ['"', "'"])
def test_quotes_that_docker_leaves_around_a_value_are_named(env, quote):
    """`docker run --env-file .env` keeps the quotes that the router drops when it reads the file
    itself. `check` called the keys valid, and every caller with the right one got a 401."""
    key = "r" * 24
    env(
        **LIVE | {"ROUTER_API_KEY": f"{quote}{key}{quote}"}, LLM_BASE_URL=f"{quote}http://g/{quote}"
    )
    with pytest.raises(ConfigError) as error:
        Settings.from_env()
    assert str(error.value) == "; ".join(
        f"{name} must not have quotes around it (docker --env-file keeps them)"
        for name in ("ROUTER_API_KEY", "LLM_BASE_URL")
    )
    env(ROUTER_API_KEY=key + quote, LLM_BASE_URL="")
    assert Settings.from_env().router_key == key + quote, "a quote that is part of the key"


def test_quotes_in_the_env_file_itself_are_fine(env, monkeypatch, tmp_path):
    (tmp_path / ".env").write_text('LLM_BASE_URL="http://gateway/v1/"\n')
    values = dotenv.dotenv_values(tmp_path / ".env")
    monkeypatch.setattr(config, "load_dotenv", lambda: env(**values))
    assert Settings.from_env().llm_url == "http://gateway/v1"
