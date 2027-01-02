# AI Legal Assistant

AI contract review: upload a contract (PDF/DOCX/XLSX), then LangGraph agents review every clause
(risks, obligations, compliance, missing clauses, playbook), write an executive summary, answer
questions with cited clauses, and produce a redlined Word file.

## Stack
- **API:** FastAPI (`apps/api`), Pydantic v2, settings from `.env` via `apps/api/core/config.py`
- **LLM:** Groq `openai/gpt-oss-120b` (configurable with `LLM_MODEL`) through `langchain-groq`
- **Clauses:** `ai/chunking/clause_extractor.py` splits contracts deterministically
- **RAG (Q&A only):** `ai/rag/` embeds clauses locally (FastEmbed) into Chroma (`data/vector_db/`).
  The full review does not retrieve: it reads every clause
- **UI:** Streamlit (`apps/ui`), which calls the API at `http://localhost:8000/api/v1`
- **Package manager:** `uv` (Python ≥ 3.11)

## Commands (run from the repo root)
```bash
docker compose up --build                         # API + UI in containers
uv sync                                           # install deps
uv run uvicorn apps.api.main:app --reload         # API  → http://localhost:8000/docs
uv run streamlit run apps/ui/app.py               # UI   → http://localhost:8501
uv run pytest                                     # tests
uv run ruff check . && uv run ruff format .       # lint + format
```
Always run from the repo root: imports are `apps.api...`, and `.env` and `data/` are resolved
relative to the working directory. `python apps/api/main.py` from inside `apps/api` does not work.

## Request flow
```
POST /documents/upload → DocumentService → loader (pdf/docx/xlsx; scanned PDF pages are OCR'd with Tesseract)
                       → metadata_store.save_document (full text, data/processed/<id>.json)
POST /analysis/documents/{id}/jobs → background job (services/jobs.py); poll GET /jobs/{job_id} for
                       progress, then GET /analysis/documents/{id} for the saved result
                       ?retry_failed=true reruns only the steps the saved review reports errors for
POST /analysis/documents/{id} → (same work, blocking) ContractReviewService → LangGraph pipeline (ai/pipeline/graph.py):
                       extract_clauses → classify (type, parties, governing law)
                       → risk | obligation | compliance review (parallel, every clause, Pydantic output)
                         + missing_clauses + playbook_review → verify (drop findings whose quote isn't in the text)
                       → summarize (executive summary from verified findings only)
POST /redlines/documents/{id}/jobs → background job; then GET /redlines/documents/{id} downloads the .docx
POST /redlines/documents/{id} → (blocking) RedlineService: latest saved review → RedlineDrafter (LLM edits per clause,
                       anchored + verified) → utils/docx_redline (tracked changes + comments) → .docx
GET /playbook → the built-in default; POST /playbook/validate → check a user's own (nothing stored).
                       Users' playbooks live in their browser and are sent with the review job
DELETE /documents/{id} → remove the upload and everything made from it, including indexed clauses
POST /analysis/documents/{id}/questions → QuestionService → QuestionAnswerer: retrieve this document's closest
                       clauses (long contracts) → answer with citations → verify quotes → status answered/not_in_contract/unverified
```

## Layout
| Path | What lives there |
|---|---|
| `apps/api/api/v1/routes/` | HTTP routes only. Keep them thin and call services |
| `apps/api/services/` | Business logic; `jobs.py` runs slow work in a background thread pool with progress (in memory: lost on restart, results are on disk) |
| `apps/api/ai/pipeline/` | Agent pipeline: `graph.py` (LangGraph), `review_agent.py`, `contract_steps.py` (classifier, missing clauses, summary), `playbook_reviewer.py`, `redline_drafter.py`, `question_answerer.py`, `verifier.py` |
| `apps/api/ai/rag/` | `embeddings.py` (local model), `clause_index.py` (Chroma index, searched per document) |
| `apps/api/ai/checklists.py` | Picks a checklist from `apps/api/checklists/checklists.json` by contract type for the missing-clause step |
| `apps/api/ai/prompts/` | Prompt templates, one module per agent |
| `apps/api/models/` | Pydantic models for API input and output |
| `apps/api/db/` | `metadata_store.py` (document text, latest review, latest redline, original upload by id), `playbook_store.py` (default playbook only) |
| `apps/api/playbooks/` | Built-in default playbook (JSON) |
| `apps/api/utils/docx_redline.py` | Writes Word tracked changes (`w:ins`/`w:del`) and comments; `text_utils.find_span` locates quotes |
| `apps/api/core/llm.py` | `get_llm(api_key)`: one cached client per Groq key, with its own rate-limit pause. Use it instead of building `ChatGroq` per request |
| `apps/ui/views/` | The pages, registered in `app.py`. Not named `pages/`: Streamlit would then run a page file without `app.py` |
| `apps/ui/components/` | Shared Streamlit views; `report_markdown.py` has `md_escape` for any model/contract text shown as Markdown |
| `tests/` | pytest. Mirrors `apps/api` (`tests/services`, `tests/ai`, …); `tests/ui` uses Streamlit `AppTest` |

## Rules
- **Never read, print or commit `.env`.** Secrets come from `.env` (template: `.env.example`).
- **Never log or store a user's Groq key.** It arrives in the `X-Groq-Api-Key` header.
- **Never commit runtime data:** `data/uploads/`, `data/processed/`, `data/vector_db/`, `data/playbooks/`, `data/playbook.json`.
- **Mock LLM calls in tests.** Tests must run offline and must not need a Groq key.
- **New agent = agent + prompt + schema + test + wiring.** Use the `new-legal-agent` skill.
- LLM output that the code consumes should be validated with a Pydantic model, not passed on as a raw string.
- Contract text and anything the model wrote from it is untrusted: fence it in prompts
  (`<contract>`, `<profile>`, `<findings>`, `<question>`, with tags stripped) and pass it through `md_escape` in the UI.
- Use the shared `get_llm()` client; don't build an LLM client per request.
- Use timezone-aware datetimes: `datetime.now(timezone.utc)`, not `datetime.utcnow()`.
- Commits follow Conventional Commits (`feat:`, `fix:`, `chore:`, `test:`, `docs:`, `refactor:`).
- Line endings: the repo stores LF and Windows checkouts use `core.autocrlf=true`. Don't mass-convert files.

## Working style
The main session plans and decides. Delegate to sub-agents in `.claude/agents/`:
- `code-reviewer`: review a diff before committing
- `test-writer`: add or extend pytest coverage for changed code
- `legal-prompt-engineer`: change or tune prompts in `ai/prompts/`
- `security-auditor`: uploads, deserialization, secrets and dependency risks

## Known gaps / roadmap
Done: clause-by-clause review (risks, obligations, compliance, missing clauses, playbook,
Indian-law checks, executive summary) with a citation verifier; contract Q&A with verified
citations; redlined Word file; background jobs with live progress and rate-limit waits in the UI;
retry of failed steps; checklists by contract type; several named playbooks; OCR for scanned PDFs;
public mode (`PUBLIC_MODE=true`: own Groq key required, uploads expire, API docs off);
choosing your side (`party` on the review job) for risks, compliance, missing clauses, summary
and redline; Docker Compose; CI (`.github/workflows/ci.yml`).
1. **No accounts.** A document is protected only by its unguessable id. When hosting, expose only the
   Streamlit UI, keep the API on localhost, and add HTTPS. No per-visitor request limit yet.
2. Jobs are in-process and in-memory: fine for one local API process. A multi-worker
   deployment needs a shared queue (e.g. Redis + RQ/Celery).
3. Groq's free tier is often too small for a full review (8000 tokens a minute, 100 requests a day).
4. OCR reads English only. The checklists have not been reviewed by a lawyer or run live.
5. Next: an evaluation set of real contracts to measure accuracy.
