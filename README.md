# ⚖️ AI Legal Assistant

[![CI](https://github.com/OmkarRumane/Legal_AI_Assistant-RAG/actions/workflows/ci.yml/badge.svg)](https://github.com/OmkarRumane/Legal_AI_Assistant-RAG/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

AI contract review for Indian businesses. Upload a contract (PDF, DOCX or XLSX) and a team of
AI agents reads **every clause**:

- **Risks**: one-sided liability, unilateral termination, ambiguous terms, and more
- **Obligations**: who must do what, and by when
- **Compliance**: including an Indian-law checklist (Contract Act s.27/28/73-74, stamp duty,
  DPDP Act 2023, arbitration seat, MSMED payment terms, GST/FEMA/IT Act)
- **Missing clauses**: standard clauses this type of contract should have but doesn't
- **Playbook check**: each of *your* standard positions → meets / fallback / deviates / not addressed
- **Executive summary**: overall risk and the key actions to take

Say **which side you are on** and risks, missing clauses, the summary and the redline are written
for you.

Every finding cites the clause and an exact quote, and a verifier drops anything whose quote
isn't actually in the contract. You can then:

- **Ask questions** about the contract and get answers that cite the clauses they rely on
- **Download a redlined Word file**: tracked changes and margin comments that fix the gaps,
  ready to send back to the other side
- **Download a report** (Markdown / JSON)

> This tool supports, and does not replace, review by a qualified lawyer.

## What it looks like

A review of a made-up, one-sided NDA from `evals/contracts/`.

![Report with overall risk, counts and parties](docs/report.jpg)

![Risks, each with its quote, reason and recommendation](docs/risks.jpg)

## How accurate is it

One run per contract on 8 made-up contracts, 29 December 2026 ([details](evals/RESULTS.md)).
Neither the contracts nor the answer keys were reviewed by a lawyer.

| Measure | Score |
|---|---|
| Planted risks found | 31 of 32 |
| Compliance points found | 6 of 7 |
| Missing clauses found | 8 of 10 |
| Playbook statuses correct (services contract) | 22 of 24 |
| Risk findings on the 4 mostly fair contracts (noise) | 10 |

## Quick start

### With Docker

```bash
cp .env.example .env        # then put your GROQ_API_KEY in .env (or type it in the app)
docker compose up --build   # then open http://localhost:8501
```

### Without Docker

Requires Python ≥ 3.11, [uv](https://docs.astral.sh/uv/) and a [Groq](https://console.groq.com) API key.

```bash
uv sync
cp .env.example .env        # then put your GROQ_API_KEY in .env

# terminal 1: API (http://localhost:8000/docs)
uv run uvicorn apps.api.main:app --reload

# terminal 2: UI (http://localhost:8501)
uv run streamlit run apps/ui/app.py
# other ports: add --port 8002 to uvicorn and set API_URL=http://localhost:8002/api/v1 for the UI
```

Run both commands from the repo root. A Groq key typed in the UI sidebar is used instead of the
one in `.env`.

In the UI:
1. **Upload** a contract.
2. **Analyze**: optionally say which side you are on, click *Review whole contract* and watch each step complete. Ask questions below.
   If some steps fail, *Retry failed steps* reruns only those.
3. **Reports**: download the report, or click *Create redlined Word file*.
4. **Playbook**: edit your standard positions. They are saved in your browser and apply to your next review.

Uploads are limited to 10 MB, 400,000 characters of text and, for scanned PDFs, 50 OCR pages.

## How it works

```mermaid
flowchart LR
    U[Upload PDF, DOCX, XLSX] --> X[Extract text] --> S[Split into clauses]
    S --> C[Classify: type, parties, law]
    C --> R[Risk review]
    C --> O[Obligations]
    C --> P[Compliance]
    C --> M[Missing clauses]
    C --> B[Playbook check]
    R & O & P & M & B --> V[Verify every quote]
    V --> E[Executive summary]
    E --> Out[Report and redlined Word file]
    S --> I[(Local vector index)] --> Q[Q&A with citations]
```

The five reviews run in parallel and each reads every clause.

### Questions use RAG

At upload, every clause is embedded on your machine (FastEmbed, `BAAI/bge-small-en-v1.5`) and
stored in a Chroma index under `data/vector_db/`. A question about a long contract retrieves the
closest clauses of that contract and answers from them; short contracts are sent in full. The
full review does not use retrieval: it reads every clause. The first upload downloads the
embedding model into `data/models/`, so it needs internet access and takes longer. Set `EMBEDDING_MODEL` in `.env`
to use another FastEmbed model.

- **LangGraph** orchestrates the agents. **Groq** (`openai/gpt-oss-120b` by default, set `LLM_MODEL` in `.env` to change) does the
  reading, and every LLM output is validated with **Pydantic** structured output.
- Reviews and redlines run as **background jobs**, so the UI can show live progress.
- When Groq rate-limits a key, calls pause and resume, for up to `LLM_RATE_LIMIT_WAIT_SECONDS`
  (default 600) per call.
- NDAs, employment, lease and services contracts are also checked for missing clauses against
  the checklists in `apps/api/checklists/checklists.json`.
- Contract text is treated as untrusted input: it is fenced in prompts and escaped in the UI.
- Redlines are written as real Word revisions (`w:ins`/`w:del`). An edit is only placed inside
  its own clause, where its text occurs exactly once. Paragraphs containing fields, links,
  notes or existing tracked changes are never rewritten.

## API

| Method & path | What it does |
|---|---|
| `POST /api/v1/documents/upload` | Upload a PDF/DOCX/XLSX; returns its `document_id` |
| `POST /api/v1/analysis/documents/{id}/jobs` | Start a review (202 + job); `?retry_failed=true` reruns failed steps |
| `GET  /api/v1/jobs/{job_id}` | Job status, current step and progress |
| `GET  /api/v1/analysis/documents/{id}` | Latest review (`ContractAnalysis`) |
| `POST /api/v1/analysis/documents/{id}/questions` | Ask a question; answer with verified citations |
| `POST /api/v1/redlines/documents/{id}/jobs` | Start drafting the redline (needs a review) |
| `GET  /api/v1/redlines/documents/{id}` | Download the latest redlined `.docx` |
| `GET /api/v1/playbook`, `POST /api/v1/playbook/validate` | The default playbook; check your own |
| `DELETE /api/v1/documents/{id}` | Delete a contract and its results |
| `GET /api/v1/health` | Health check |

`POST /api/v1/analysis/documents/{id}` and `POST /api/v1/redlines/documents/{id}` do the same
work as the job endpoints in a single blocking request. Interactive docs are at `/docs`. Send your own Groq key in the `X-Groq-Api-Key` header.

## Sharing it with others

Set `PUBLIC_MODE=true` in `.env`: each visitor then enters their own Groq key in the sidebar (the
server's key is never used), each key can run 2 jobs at a time, uploads are deleted after `RETENTION_HOURS` (default 24) and the API
docs are off. Expose only the Streamlit UI (set `server.address` in `.streamlit/config.toml` behind
an HTTPS proxy) and keep the API on localhost.

## Playbook

A default customer-side, Indian-law playbook ships in
`apps/api/playbooks/default_playbook.json`. It has 12 rules: liability cap, indemnity,
termination, payment, governing law, confidentiality, IP, data protection, renewal,
non-compete, assignment and force majeure. Edit it on the **Playbook** page. Your playbooks are saved in your own browser and sent with each
review; the server keeps none. Download a copy to move them to another browser.

## Checking accuracy

`evals/contracts/` holds fictional contracts (services, NDA, employment, lease; one one-sided and
one mostly fair of each). `evals/keys/` = what a good review of each should find; not
lawyer-reviewed.

```bash
uv run python -m evals.build_contracts     # Word files in evals/build/, to upload and review
uv run python -m evals.score --all         # score the saved reviews and total them
uv run python -m evals.score data/processed/<document_id>.analysis.json   # one review
```

Single-review form: default key `evals/services_agreement.json`; `--key` overrides. Latest scores
are in [`evals/RESULTS.md`](evals/RESULTS.md).

Question retrieval has its own evaluation, described in [`evals/README.md`](evals/README.md):

```bash
uv run python -m evals.run              # retrieval only, no Groq key
uv run python -m evals.run --answers    # also scores Groq's answers
```

## Engineering choices

| Choice | Why |
|---|---|
| Clauses are split by rules, not by the model | Same input, same clauses; citations stay stable and it costs nothing |
| The full review reads every clause; only Q&A retrieves | A review must not skip a clause because search ranked it low |
| Every quote is checked against the contract | Catches invented evidence. It does not prove the conclusion is right |
| Contract text is fenced and escaped | A contract is untrusted input and may try to instruct the model |
| Structured output validated with Pydantic | The code never parses free text from the model |

## Project layout

```
apps/api/
  api/v1/routes/     HTTP routes (thin)
  core/              settings, Groq client and rate limiting, logging
  services/          business logic, background jobs
  ai/pipeline/       LangGraph graph, review agents, classifier, playbook, Q&A, redline drafter, verifier
  ai/prompts/        prompt templates
  ai/chunking/       clause extractor
  ai/rag/            embeddings and the clause vector index
  ai/loaders/        PDF / DOCX / XLSX text extraction
  models/            Pydantic models
  db/                document, review and redline storage under data/; default playbook loader
  checklists/        standard clauses by contract type
  playbooks/         built-in default playbook
  utils/             Word tracked-changes writer, text matching
apps/ui/             Streamlit app (pages + shared components)
evals/               sample contracts, answer keys and scoring
tests/               pytest (offline: LLM calls are mocked)
```

## Development

```bash
uv run pytest                                  # offline test suite
uv run ruff check . && uv run ruff format .    # lint + format
```

This repo includes a [Claude Code](https://claude.com/claude-code) setup: `CLAUDE.md` holds the
project rules, and `.claude/` has sub-agents (code reviewer, test writer, legal prompt
engineer, security auditor), skills (`new-legal-agent`, `commit`, `run-app`) and hooks. The
hooks block committing secrets and auto-format Python.

## Limitations

- **No accounts.** A contract is protected only by its unguessable document ID.
- Jobs run in the API process and live in memory. Use a single worker, or add a shared queue
  (e.g. Redis) for multi-worker deployments.
- Scanned PDFs are read with OCR if Tesseract is installed (found on PATH or through
  `TESSERACT_CMD`). English only; check the text of poor scans.
- Not yet benchmarked on a large set of real contracts. Check results before relying on them.

## License

[MIT](LICENSE)
