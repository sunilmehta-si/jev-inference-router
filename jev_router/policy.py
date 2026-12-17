"""Python's side of the decision: whether Jev's answer is certain enough to act on."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Policy:
    confidence_min: float = 0.65
    needs_context_max: float = 0.65
    relevance_min: float = 1.2

    @classmethod
    def of(cls, settings):
        return cls(settings.confidence_min, settings.needs_context_max, settings.relevance_min)

    def apply(self, decision, documents):
        """(route, reason, documents to answer from). Uncertainty always ends in a clarification."""
        if decision.confidence < self.confidence_min:
            return "clarify", "low_confidence", []
        if decision.needs_context >= self.needs_context_max:
            return "clarify", "needs_context", []
        if decision.selected_route == "retrieve":
            relevant = [
                d for d in documents if decision.relevance.get(d["id"], 0) >= self.relevance_min
            ]
            if not relevant:
                return "clarify", "no_relevant_document", []
            return "retrieve", "accepted", relevant
        return decision.selected_route, "accepted", []
