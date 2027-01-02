import math
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv

# Each setting and the environment variable that sets it. A variable that is unset or blank
# leaves the default below.
VARIABLES = {
    "mode": "ROUTER_MODE",
    "host": "ROUTER_HOST",
    "port": "ROUTER_PORT",
    "typesafe_key": "TYPESAFE_API_KEY",
    "router_key": "ROUTER_API_KEY",
    "llm_key": "LLM_API_KEY",
    "typesafe_model": "TYPESAFE_MODEL",
    "llm_model": "LLM_MODEL",
    "llm_url": "LLM_BASE_URL",
    "confidence_min": "ROUTE_CONFIDENCE_MIN",
    "needs_context_max": "ROUTE_NEEDS_CONTEXT_MAX",
    "relevance_min": "ROUTE_RELEVANCE_MIN",
    "fallback": "ROUTER_FALLBACK",
    "decision_timeout": "DECISION_TIMEOUT_SECONDS",
    "request_timeout": "REQUEST_TIMEOUT_SECONDS",
    "daily_budget_usd": "JEV_DAILY_BUDGET_USD",
    "cache_entries": "ROUTER_CACHE_ENTRIES",
    "cache_seconds": "ROUTER_CACHE_SECONDS",
    "breaker_failures": "JEV_BREAKER_FAILURES",
    "breaker_seconds": "JEV_BREAKER_SECONDS",
    "requests_per_minute": "ROUTER_REQUESTS_PER_MINUTE",
    "max_active": "ROUTER_MAX_ACTIVE",
}


def sendable(key):
    """Whether every client sends the key as the same bytes in a header. Outside ASCII some send
    UTF-8, some Latin-1, and most refuse to."""
    return key.isascii() and key.isprintable()


class ConfigError(ValueError):
    """Everything wrong with the configuration, by variable name and never by value."""


@dataclass(frozen=True)
class Settings:
    mode: str = "demo"
    host: str = "127.0.0.1"
    port: int = 8100
    typesafe_key: str = field(default="", repr=False)
    router_key: str = field(default="", repr=False)
    llm_key: str = field(default="", repr=False)
    typesafe_model: str = "jev-1.13.0"
    llm_model: str = "mlx-community/Qwen2.5-7B-Instruct-4bit"
    llm_url: str = "http://127.0.0.1:8000/v1"
    confidence_min: float = 0.65
    needs_context_max: float = 0.65
    relevance_min: float = 1.2
    fallback: str = "clarify"
    decision_timeout: float = 8.0
    request_timeout: float = 45.0
    daily_budget_usd: float = 0.0
    cache_entries: int = 500
    cache_seconds: float = 600.0
    breaker_failures: int = 5
    breaker_seconds: float = 30.0
    requests_per_minute: int = 30
    max_active: int = 4

    def __post_init__(self):
        problems = list(self.problems())
        if problems:
            raise ConfigError("; ".join(problems))

    def problems(self):
        if self.mode not in {"demo", "live"}:
            yield "ROUTER_MODE must be demo or live"
        if not 1 <= self.port <= 65535:
            yield "ROUTER_PORT must be between 1 and 65535"
        if self.fallback not in {"clarify", "rules"}:
            yield "ROUTER_FALLBACK must be clarify or rules"
        if self.mode == "live" and (not self.typesafe_key or not self.router_key):
            yield "Live mode requires TYPESAFE_API_KEY and ROUTER_API_KEY"
        if self.mode == "live" and (not sendable(self.typesafe_key) or " " in self.typesafe_key):
            # The SDK refuses such a key when the router starts: a placeholder left in .env.
            yield "TYPESAFE_API_KEY must be printable ASCII without spaces"
        if not sendable(self.router_key):
            # Asked for in demo mode too. No caller could send it, so each would get a 401.
            yield "ROUTER_API_KEY must be printable ASCII"
        if self.mode == "live" and not sendable(self.llm_key):
            yield "LLM_API_KEY must be printable ASCII"
        for name, top in (("confidence_min", 1), ("needs_context_max", 1), ("relevance_min", 2)):
            if not 0 <= getattr(self, name) <= top:
                yield f"{VARIABLES[name]} must be between 0 and {top}"
        for name in ("decision_timeout", "request_timeout", "breaker_seconds", "cache_seconds"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value > 0):
                yield f"{VARIABLES[name]} must be a positive number of seconds"
        if self.decision_timeout >= self.request_timeout:
            # The whole answer would end first, in a 504, and never reach the fallback.
            yield "DECISION_TIMEOUT_SECONDS must be less than REQUEST_TIMEOUT_SECONDS"
        for name in ("requests_per_minute", "max_active", "breaker_failures"):
            if getattr(self, name) < 1:
                yield f"{VARIABLES[name]} must be at least 1"
        if not (math.isfinite(self.daily_budget_usd) and self.daily_budget_usd >= 0):
            yield "JEV_DAILY_BUDGET_USD must be 0 (no budget) or an amount in dollars"
        if self.cache_entries < 0:
            yield "ROUTER_CACHE_ENTRIES must be 0 (no cache) or more"
        try:
            url = urlsplit(self.llm_url)
            # Reading the port checks it: one that is no number up to 65535 raises, as an
            # unclosed bracket does above. The client would refuse either at every question.
            address = url.scheme in {"http", "https"} and url.hostname and url.port != 0
            # The client's own rules: it refuses an IPv4 address with a part above 255, a control
            # character, and a name that IDNA does not allow.
            address = address and httpx.URL(self.llm_url).host
        except (ValueError, httpx.InvalidURL):
            address = False
        if not address:
            yield "LLM_BASE_URL must be an http:// or https:// address"
        elif "?" in self.llm_url or "#" in self.llm_url:
            # The paths are added at the end, so they would land in the query or the fragment.
            yield "LLM_BASE_URL must not have a query or a fragment"
        elif self.mode == "live" and self.llm_key and (url.username or url.password):
            # There is one Authorization header, and the client would put the login in it.
            yield "LLM_BASE_URL must not have a login (user:password@) when LLM_API_KEY is set"

    @classmethod
    def from_env(cls):
        try:
            load_dotenv()
        except UnicodeDecodeError:
            raise ConfigError(".env must be UTF-8 text") from None
        except OSError as error:
            raise ConfigError(f".env cannot be read: {error.strerror}") from None
        values, problems = {}, []
        for name, variable in VARIABLES.items():
            text = os.getenv(variable, "").strip()
            if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'":
                problems.append(
                    f"{variable} must not have quotes around it (docker --env-file keeps them)"
                )
                # Go on with what was meant, so that only the quotes are named for it.
                text = text[1:-1].strip()
            if not text:
                continue
            kind = type(getattr(cls, name))
            try:
                values[name] = kind(text)
            except ValueError:
                noun = "a whole number" if kind is int else "a number"
                problems.append(f"{variable} must be {noun}")
        if "llm_url" in values:
            values["llm_url"] = values["llm_url"].rstrip("/")
        try:
            settings = cls(**values)
        except ConfigError as exc:
            problems.append(str(exc))
        if problems:
            raise ConfigError("; ".join(problems))
        return settings
