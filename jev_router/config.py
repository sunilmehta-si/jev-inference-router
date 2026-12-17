import math
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from dotenv import load_dotenv

# Each setting and the environment variable that sets it. A variable that is unset or blank
# leaves the default below.
VARIABLES = {
    "mode": "ROUTER_MODE",
    "typesafe_key": "TYPESAFE_API_KEY",
    "router_key": "ROUTER_API_KEY",
    "llm_key": "LLM_API_KEY",
    "typesafe_model": "TYPESAFE_MODEL",
    "llm_model": "LLM_MODEL",
    "llm_url": "LLM_BASE_URL",
    "confidence_min": "ROUTE_CONFIDENCE_MIN",
    "decision_timeout": "DECISION_TIMEOUT_SECONDS",
    "request_timeout": "REQUEST_TIMEOUT_SECONDS",
    "requests_per_minute": "ROUTER_REQUESTS_PER_MINUTE",
    "max_active": "ROUTER_MAX_ACTIVE",
}


class ConfigError(ValueError):
    """Everything wrong with the configuration, by variable name and never by value."""


@dataclass(frozen=True)
class Settings:
    mode: str = "demo"
    typesafe_key: str = field(default="", repr=False)
    router_key: str = field(default="", repr=False)
    llm_key: str = field(default="", repr=False)
    typesafe_model: str = "jev-1.13.0"
    llm_model: str = "mlx-community/Qwen2.5-7B-Instruct-4bit"
    llm_url: str = "http://127.0.0.1:8000/v1"
    confidence_min: float = 0.65
    decision_timeout: float = 8.0
    request_timeout: float = 45.0
    requests_per_minute: int = 30
    max_active: int = 4

    def __post_init__(self):
        problems = list(self.problems())
        if problems:
            raise ConfigError("; ".join(problems))

    def problems(self):
        if self.mode not in {"demo", "live"}:
            yield "ROUTER_MODE must be demo or live"
        if self.mode == "live" and (not self.typesafe_key or not self.router_key):
            yield "Live mode requires TYPESAFE_API_KEY and ROUTER_API_KEY"
        if not 0 <= self.confidence_min <= 1:
            yield "ROUTE_CONFIDENCE_MIN must be between 0 and 1"
        for name in ("decision_timeout", "request_timeout"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value > 0):
                yield f"{VARIABLES[name]} must be a positive number of seconds"
        for name in ("requests_per_minute", "max_active"):
            if getattr(self, name) < 1:
                yield f"{VARIABLES[name]} must be at least 1"
        url = urlsplit(self.llm_url)
        if url.scheme not in {"http", "https"} or not url.hostname:
            yield "LLM_BASE_URL must be an http:// or https:// address"

    @classmethod
    def from_env(cls):
        load_dotenv()
        # Prevent SDK debug logging of user inputs and responses.
        os.environ["TYPESAFE_LOG_LEVEL"] = "off"
        values, problems = {}, []
        for name, variable in VARIABLES.items():
            text = os.getenv(variable, "").strip()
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
