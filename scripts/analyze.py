"""What the recorded live evaluation can and cannot say. Reads the report, calls nothing.

python scripts/analyze.py            print the analysis
python scripts/analyze.py --write    update evaluations/analysis.md"""

import argparse
import json
import math
from datetime import datetime
from operator import eq
from pathlib import Path

EVALUATIONS = Path(__file__).resolve().parents[1] / "evaluations"
LIMITS = (0.0, 0.5, 0.6, 0.65, 0.7, 0.8, 0.9, 0.96)
DEFAULT_LIMIT = 0.65


def wilson(right, total, z=1.96):
    """The 95% interval for a share, which holds at the edges where right ± error does not."""
    share, spread = right / total, z * z / total
    middle = (share + spread / 2) / (1 + spread)
    half = z * math.sqrt(share * (1 - share) / total + spread / (4 * total)) / (1 + spread)
    return max(0.0, middle - half), min(1.0, middle + half)


def most_wrong(total, confidence=0.95):
    """With no mistake in `total` cases, the highest error rate that this would still allow."""
    return 1 - (1 - confidence) ** (1 / total)


def paired(first, second, expected):
    """(only the first is right, only the second is right, exact two-sided p) over the same cases.

    This is McNemar's test: the cases both get right or both get wrong say nothing about which
    is better."""
    only_first = sum(a == e != b for a, b, e in zip(first, second, expected, strict=True))
    only_second = sum(b == e != a for a, b, e in zip(first, second, expected, strict=True))
    n, k = only_first + only_second, min(only_first, only_second)
    p = min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2**n)
    return only_first, only_second, p


def has_document(row, relevance_min):
    """Whether the policy had a document to answer from. A report older than 0.3.0 does not say."""
    relevance = row.get("relevance")
    if row["selected_route"] != "retrieve" or relevance is None:
        return True
    return any(score >= relevance_min for score in relevance.values())


def at_limit(rows, confidence_min, needs_context_max=0.65, relevance_min=1.2):
    """The policy with another confidence limit: (answered, of those wrong, clarified in vain)."""
    answered = [
        r
        for r in rows
        if r["confidence"] >= confidence_min
        and r["needs_context"] < needs_context_max
        and r["selected_route"] != "clarify"
        and has_document(r, relevance_min)
    ]
    wrong = sum(r["selected_route"] != r["expected"] for r in answered)
    due = sum(r["expected"] != "clarify" for r in rows)
    # A question answered by the wrong route was answered: it is in `wrong`, and not here too.
    return len(answered), wrong, due - sum(r["expected"] != "clarify" for r in answered)


def percent(value):
    return f"{value:.0%}"


def analysis(report):
    rows = report["results"]
    if not rows:
        raise SystemExit("The report has no questions")
    expected = [r["expected"] for r in rows]
    # A failed call has no route and no numbers: a wrong answer above, and nothing to weigh below.
    decided = [r for r in rows if r["route"] is not None]
    systems = {
        "Jev with the policy": [r["route"] for r in rows],
        "Jev's choice alone": [r.get("selected_route") for r in rows],
    }
    if "qwen_results" in report:  # Only a run with --include-qwen has them.
        systems["Local Qwen"] = [r["route"] for r in report["qwen_results"]]
    made = datetime.fromisoformat(report["created_utc"])
    total, given = len(rows), len(decided)
    out = [
        f"# What {total} questions can say",
        "",
        "Made by `scripts/analyze.py` from `live-results.json`, "
        f"the run of {made.day} {made:%B %Y}. "
        "It calls no model.",
        "",
        "## The scores and their range",
        "",
        "| System | Right | 95% interval |",
        "|---|---:|---:|",
    ]
    scores = {name: sum(map(eq, routes, expected)) for name, routes in systems.items()}
    scores["Keyword rules"] = report["rules"]["correct"]
    lows, highs = zip(*(wilson(right, total) for right in scores.values()), strict=True)
    for (name, right), low, high in zip(scores.items(), lows, highs, strict=True):
        out.append(f"| {name} | {right}/{total} | {percent(low)} to {percent(high)} |")
    ranking = (
        "The intervals overlap almost entirely: the suite does not rank these systems."
        if max(lows) <= min(highs)
        else "The intervals do not all overlap."
    )
    if "Local Qwen" in systems:
        jev, qwen = systems["Jev with the policy"], systems["Local Qwen"]
        only_jev, only_qwen, p = paired(jev, qwen, expected)
        ranking += (
            f" Question by question, Jev with the policy got {only_jev} right "
            f"that Qwen got wrong, and Qwen {only_qwen} that "
            f"Jev got wrong (exact McNemar p = {p:.2f})."
        )
    out += ["", ranking, ""]
    if not decided:
        out += [
            f"Jev gave no decision for any of the {total} questions. That counts as wrong above, "
            "and leaves nothing to say about the limits.",
            "",
        ]
        return "\n".join(out)
    if given < total:
        out += [
            f"Jev gave no decision for {total - given} of the {total} questions. That "
            "counts as wrong above and is left out below.",
            "",
        ]
    basis = (
        "with the same recorded decisions and relevance scores:"
        if all("relevance" in r for r in decided)
        else "with the same recorded decisions, if the search also had a relevant "
        "document for each project question (this report does not hold the relevance scores; "
        "a new one does):"
    )
    out += [
        "## The confidence limit",
        "",
        "The policy turns a decision below the limit into a clarification. What other limits "
        f"would have done {basis}",
        "",
        "| Confidence limit | Answered | Wrong route | Clarified although answerable |",
        "|---:|---:|---:|---:|",
    ]
    # A report that does not name the other two limits was made with their defaults.
    others = report.get("needs_context_max", 0.65), report.get("relevance_min", 1.2)
    marks = {report["confidence_threshold"]: " (this run)", DEFAULT_LIMIT: " (the default)"}
    for limit in sorted({*LIMITS, *marks}):
        answered, wrong, in_vain = at_limit(decided, limit, *others)
        mark = marks.get(limit, "")
        out.append(f"| {limit:.2f}{mark} | {answered} | {wrong} | {in_vain} |")
    mistakes = given - scores["Jev's choice alone"]
    clear = [r["needs_context"] for r in decided if r["expected"] != "clarify"]
    vague = [r["needs_context"] for r in decided if r["expected"] == "clarify"]
    choice = (
        f"Jev's own choice was wrong for {mistakes} of {given} questions. The table shows how many "
        "of those answers each limit would have stopped, and how many right ones with them."
        if mistakes
        else f"Jev's own choice was wrong 0 times in {given}, so here the limit could only "
        "cost: it stopped right answers and no wrong one. That is not a reason to lower it. "
        "A limit earns its place on mistakes, and this suite has none to catch. No mistake in "
        f"{given} questions is still compatible with an error rate of up to "
        f"{percent(most_wrong(given))}."
    )
    if clear and vague:
        separation = (
            "Any limit between the two separates them, so the default of 0.65 is in the gap and "
            "the suite cannot say where in it is best."
            if max(clear) < 0.65 <= min(vague)
            else "The default of 0.65 does not separate the two."
        )
        context = (
            f"Questions that could be answered got at most {max(clear):.2f}, and questions that "
            f"lacked context at least {min(vague):.2f}. {separation}"
        )
    else:
        kind = "that lacked context" if clear else "that could be answered"
        context = f"Jev decided no question {kind}, so this run cannot say what the limit is worth."
    out += [
        "",
        choice,
        "",
        "## The missing-context limit",
        "",
        context,
        "",
        "## What would say more",
        "",
        "Questions that Jev gets wrong, written by someone else, and kept apart from the ones "
        "used to choose a limit.",
        "",
    ]
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    text = analysis(json.loads((EVALUATIONS / "live-results.json").read_text()))
    if parser.parse_args().write:
        (EVALUATIONS / "analysis.md").write_text(text)
    else:
        print(text)


if __name__ == "__main__":
    main()
