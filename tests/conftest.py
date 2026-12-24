import pytest

from apps.api.ai.rag import clause_index, embeddings
from apps.api.models.analysis import Clause
from tests import fake_embeddings

SAMPLE_CONTRACT = """SERVICES AGREEMENT
This Agreement is made between Acme Pvt Ltd ("Client") and Beta Solutions LLP ("Vendor").

1. Services
The Vendor shall deliver the software modules described in Schedule A within 30 days.

2. Payment
The Client shall pay all invoices within 15 days. Late payments attract interest at 24% per annum.

3. Liability
The Vendor's liability is unlimited for any loss whatsoever.

4. Termination
Either party may terminate this Agreement at any time without notice.

5. Governing Law
This Agreement is governed by the laws of India and courts at Mumbai have exclusive jurisdiction.
"""


@pytest.fixture(autouse=True)
def offline_clause_index(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(clause_index, "VECTOR_DIR", str(tmp_path_factory.mktemp("vector_db")))
    monkeypatch.setattr(embeddings, "embed_passages", fake_embeddings.embed_passages)
    monkeypatch.setattr(embeddings, "embed_query", fake_embeddings.embed_query)
    clause_index._shared_index.cache_clear()
    yield
    clause_index._shared_index.cache_clear()


@pytest.fixture
def sample_contract() -> str:
    return SAMPLE_CONTRACT


@pytest.fixture
def clauses() -> list[Clause]:
    return [
        Clause(clause_id="C1", heading="1. Payment", text="The Client shall pay within 15 days."),
        Clause(
            clause_id="C2",
            heading="2. Liability",
            text="The Vendor’s liability is unlimited for any loss whatsoever.",
        ),
    ]
