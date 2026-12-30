import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_QUESTION = 4000
MAX_OUTPUT_TOKENS = 512
OutputTokens = Annotated[int, Field(ge=16, le=MAX_OUTPUT_TOKENS)]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=MAX_QUESTION)
    max_tokens: OutputTokens = 192

    @field_validator("question")
    @classmethod
    def trim_question(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Question cannot be blank")
        return value


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected_route: Literal["local_llm", "retrieve", "clarify"]
    probabilities: dict[str, float]
    confidence: float = Field(ge=0, le=1)
    needs_context: float = Field(ge=0, le=1)
    relevance: dict[str, float] = Field(default_factory=dict)
    model: str
    # None when Jev did not report its usage; the decision itself is still good.
    input_tokens: int | None = Field(default=0, ge=0)
    duration_ms: float = Field(default=0, ge=0)
    # Taken from an earlier answer to the same question: no call, no cost.
    cached: bool = False
    source: Literal["jev", "demo", "rules", "local_qwen"] = "jev"

    @model_validator(mode="after")
    def valid_distribution(self):
        if set(self.probabilities) != {"local_llm", "retrieve", "clarify"}:
            raise ValueError("Unexpected routing options")
        values = list(self.probabilities.values())
        if any(not math.isfinite(p) or not 0 <= p <= 1 for p in values):
            raise ValueError("Invalid route probability")
        if not math.isclose(sum(values), 1, abs_tol=0.01):
            raise ValueError("Route probabilities do not sum to one")
        if self.probabilities[self.selected_route] < max(values) - 0.001:
            raise ValueError("Selected route is not the highest probability")
        if any(not math.isfinite(s) or not 0 <= s <= 2 for s in self.relevance.values()):
            raise ValueError("Invalid relevance score")
        return self


class Source(BaseModel):
    id: str
    text: str
    relevance: float | None = Field(description="Jev's score, 0 to 2; null when the rules chose")


class Usage(BaseModel):
    prompt_tokens: int | None
    completion_tokens: int | None


class Timing(BaseModel):
    decision_ms: float
    generation_ms: float
    total_ms: float


class ChatResponse(BaseModel):
    """An answer and how it came about."""

    mode: Literal["demo", "live"]
    route: Literal["local_llm", "retrieve", "clarify", "configuration"]
    policy_reason: str = Field(description="Why this route: accepted, low_confidence, ...")
    decision: Decision | None = Field(description="Null when no decision was needed or made")
    sources: list[Source]
    answer: str
    truncated: bool = Field(description="The answer reached max_tokens and stops there")
    usage: Usage
    timing: Timing
    estimated_jev_cost_usd: float | None = Field(description="Null when it is not known")
    generation_model: str | None


class ErrorResponse(BaseModel):
    detail: str


class OpenAIError(BaseModel):
    message: str
    type: Literal["invalid_request_error", "router_error"]
    param: None
    code: None


class OpenAIErrorResponse(BaseModel):
    error: OpenAIError
