# What 24 questions can say

Made by `scripts/analyze.py` from `live-results.json`, the run of 6 October 2026. It calls no model.

## The scores and their range

| System | Right | 95% interval |
|---|---:|---:|
| Jev with the policy | 22/24 | 74% to 98% |
| Jev's choice alone | 24/24 | 86% to 100% |
| Local Qwen | 21/24 | 69% to 96% |
| Keyword rules | 22/24 | 74% to 98% |

The intervals overlap almost entirely: the suite does not rank these systems. Question by question, Jev with the policy got 1 right that Qwen got wrong, and Qwen 0 that Jev got wrong (exact McNemar p = 1.00).

## The confidence limit

The policy turns a decision below the limit into a clarification. What other limits would have done with the same recorded decisions, if the search also had a relevant document for each project question (this report does not hold the relevance scores; a new one does):

| Confidence limit | Answered | Wrong route | Clarified although answerable |
|---:|---:|---:|---:|
| 0.00 | 16 | 0 | 0 |
| 0.50 | 16 | 0 | 0 |
| 0.60 | 15 | 0 | 1 |
| 0.65 (the default) | 14 | 0 | 2 |
| 0.70 | 14 | 0 | 2 |
| 0.80 | 14 | 0 | 2 |
| 0.90 | 12 | 0 | 4 |
| 0.96 | 10 | 0 | 6 |

Jev's own choice was wrong 0 times in 24, so here the limit could only cost: it stopped right answers and no wrong one. That is not a reason to lower it. A limit earns its place on mistakes, and this suite has none to catch. No mistake in 24 questions is still compatible with an error rate of up to 12%.

## The missing-context limit

Questions that could be answered got at most 0.32, and questions that lacked context at least 0.91. Any limit between the two separates them, so the default of 0.65 is in the gap and the suite cannot say where in it is best.

## What would say more

Questions that Jev gets wrong, written by someone else, and kept apart from the ones used to choose a limit.
