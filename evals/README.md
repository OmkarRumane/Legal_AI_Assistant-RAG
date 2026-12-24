# RAG evaluation

Three made-up long contracts (services, lease, employment) with questions whose answering clause
is known, including some the contract does not answer.

```bash
uv run python -m evals.run              # retrieval only: local, no Groq key
uv run python -m evals.run --answers    # also scores live Groq answers (slow on low rate limits)
```

## Baseline, 2026-12-24

`BAAI/bge-small-en-v1.5`, top 6 clauses, `openai/gpt-oss-120b`.

| Retrieval (35 answerable questions) | Score |
|---|---|
| Right clause ranked first | 0.486 |
| Right clause in top 3 | 0.771 |
| Right clause in top 6 | 0.886 |
| Mean reciprocal rank | 0.635 |

Answers (41 questions): 37 correct. All 6 unanswerable questions were reported as not in the
contract. All 4 failures were questions whose clause was not retrieved: 2 said the contract was
silent, and 2 answered from the wrong clause with a genuine quote, so they showed as verified.

The contracts are invented and padded with generic legal sentences, so treat the numbers as a
way to compare changes, not as accuracy on real contracts.
