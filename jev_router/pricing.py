"""What a Jev call costs: one price, used by the application and by the evaluation."""

USD_PER_MILLION_INPUT_TOKENS = 0.042


def cost_usd(input_tokens):
    """None when Jev did not report the tokens: an unknown cost is not a cost of zero."""
    if input_tokens is None:
        return None
    return input_tokens * USD_PER_MILLION_INPUT_TOKENS / 1_000_000
