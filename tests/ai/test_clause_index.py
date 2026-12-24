import pytest

from apps.api.ai.rag import clause_index as ci
from apps.api.ai.rag.clause_index import ClauseIndex, chunk_text
from apps.api.models.analysis import Clause
from tests.fake_embeddings import embed_passages, embed_query

CLAUSES = [
    Clause(clause_id="C1", heading="1. Term", text="This Agreement lasts two years."),
    Clause(clause_id="C2", heading="2. Termination", text="Either party may terminate on notice."),
    Clause(clause_id="C3", heading="3. Fees", text="Fees are payable monthly in advance."),
]


@pytest.fixture
def index(tmp_path):
    return ClauseIndex(str(tmp_path), embed_passages, embed_query)


def test_search_ranks_the_matching_clause_first(index):
    found = index.search("doc-a", "When are fees payable?", CLAUSES, limit=2)
    assert [c.clause_id for c in found][0] == "C3" and len(found) == 2


def test_search_is_scoped_to_one_document(index):
    index.index("doc-b", [Clause(clause_id="C9", heading="Fees", text="Fees payable yearly.")])
    found = index.search("doc-a", "fees payable", CLAUSES, limit=6)
    assert {c.clause_id for c in found} == {"C1", "C2", "C3"}


def test_indexing_twice_embeds_once_and_changes_replace_old_chunks(tmp_path):
    calls = []

    def counting(texts):
        calls.append(len(texts))
        return embed_passages(texts)

    index = ClauseIndex(str(tmp_path), counting, embed_query)
    index.index("doc", CLAUSES)
    index.index("doc", CLAUSES)
    assert calls == [3]

    index.index("doc", CLAUSES[:1])
    assert len(index.collection.get(where={"document_id": "doc"})["ids"]) == 1


def test_long_clause_is_chunked_and_returned_once(index):
    text = "filler words here. " * 200 + "Liquidated damages are capped."
    clause = Clause(clause_id="C1", heading="1. Damages", text=text)
    chunks = chunk_text(text)
    assert len(chunks) > 1 and all(len(c) <= ci.CHUNK_CHARS for c in chunks)
    assert chunks[-1].endswith("capped.")
    assert index.search("doc", "liquidated damages", [clause], limit=6) == [clause]


def test_empty_document(index):
    assert index.search("doc", "anything", [], limit=6) == []


def test_switching_to_a_model_with_another_vector_size(tmp_path, monkeypatch):
    ClauseIndex(str(tmp_path), embed_passages, embed_query).index("doc", CLAUSES)
    monkeypatch.setattr(ci.embeddings.settings, "embedding_model", "other-model")

    bigger = ClauseIndex(
        str(tmp_path),
        lambda texts: [v + [0.0] for v in embed_passages(texts)],
        lambda text: embed_query(text) + [0.0],
    )

    assert len(bigger.search("doc", "fees payable", CLAUSES, limit=2)) == 2


def test_large_documents_are_upserted_in_batches(index):
    index.batch_size = 2
    index.index("doc", CLAUSES)
    assert len(index.collection.get(where={"document_id": "doc"})["ids"]) == 3


def test_delete_removes_only_that_document(index):
    index.index("doc", CLAUSES)
    index.index("other", CLAUSES)

    index.delete("doc")

    assert index.collection.get(where={"document_id": "doc"})["ids"] == []
    assert index.collection.get(where={"document_id": "other"})["ids"]
