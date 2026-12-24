"""Vector index over contract clauses (Chroma), searched one document at a time.

Long clauses are embedded as overlapping chunks because the embedding model reads only about
512 tokens. A search returns the ids of the clauses whose chunks match best.
"""

import hashlib
import threading
from functools import lru_cache
from typing import Callable

import chromadb
from chromadb.config import Settings as ChromaSettings

from apps.api.ai.rag import embeddings
from apps.api.models.analysis import Clause

VECTOR_DIR = "data/vector_db"
COLLECTION = "clauses"
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200


def chunk_text(text: str) -> list[str]:
    step = CHUNK_CHARS - CHUNK_OVERLAP
    return [text[i : i + CHUNK_CHARS] for i in range(0, max(len(text) - CHUNK_OVERLAP, 1), step)]


def _fingerprint(clauses: list[Clause]) -> str:
    """Changes when the clause split or the embedding settings do, forcing a re-index."""
    digest = hashlib.sha256(
        f"{embeddings.settings.embedding_model}|{CHUNK_CHARS}|{CHUNK_OVERLAP}".encode()
    )
    for clause in clauses:
        digest.update(f"\0{clause.clause_id}\0{clause.heading}\0{clause.text}".encode())
    return digest.hexdigest()[:16]


class ClauseIndex:
    def __init__(
        self,
        path: str,
        embed_passages: Callable[[list[str]], list[list[float]]],
        embed_query: Callable[[str], list[float]],
    ):
        client = chromadb.PersistentClient(
            path=path, settings=ChromaSettings(anonymized_telemetry=False)
        )
        model = hashlib.sha256(embeddings.settings.embedding_model.encode()).hexdigest()[:8]
        self.collection = client.get_or_create_collection(
            f"{COLLECTION}-{model}",
            configuration={"hnsw": {"space": "cosine"}},
            embedding_function=None,
        )
        self.client = client
        self.batch_size = client.get_max_batch_size()
        self.embed_passages = embed_passages
        self.embed_query = embed_query

    def index(self, document_id: str, clauses: list[Clause]) -> None:
        """Store this document's clauses; does nothing if they are already indexed."""
        if not clauses:
            return
        fingerprint = _fingerprint(clauses)
        stored = self.collection.get(where={"document_id": document_id}, include=["metadatas"])
        if stored["ids"] and all(m["fingerprint"] == fingerprint for m in stored["metadatas"]):
            return

        ids, texts, metadatas = [], [], []
        for clause in clauses:
            for n, chunk in enumerate(chunk_text(clause.text)):
                ids.append(f"{document_id}:{fingerprint}:{clause.clause_id}:{n}")
                texts.append(f"{clause.heading}\n{chunk}")
                metadatas.append(
                    {
                        "document_id": document_id,
                        "clause_id": clause.clause_id,
                        "fingerprint": fingerprint,
                    }
                )
        vectors = self.embed_passages(texts)
        for start in range(0, len(ids), self.batch_size):
            batch = slice(start, start + self.batch_size)
            self.collection.upsert(
                ids=ids[batch],
                embeddings=vectors[batch],
                documents=texts[batch],
                metadatas=metadatas[batch],
            )
        stale = sorted(set(stored["ids"]) - set(ids))
        if stale:
            self.collection.delete(ids=stale)

    def delete(self, document_id: str) -> None:
        """Remove this document's clauses, including those indexed with an earlier model."""
        for collection in self.client.list_collections():
            if collection.name.startswith(f"{COLLECTION}-"):
                collection.delete(where={"document_id": document_id})

    def search(
        self, document_id: str, question: str, clauses: list[Clause], limit: int
    ) -> list[Clause]:
        """The clauses of this document closest to the question, best match first."""
        if not clauses:
            return []
        self.index(document_id, clauses)
        where = {"document_id": document_id}
        total = len(self.collection.get(where=where, include=[])["ids"])
        result = self.collection.query(
            query_embeddings=[self.embed_query(question)],
            where=where,
            n_results=total,
            include=["metadatas"],
        )
        by_id = {c.clause_id: c for c in clauses}
        ranked = dict.fromkeys(m["clause_id"] for m in result["metadatas"][0])
        return [by_id[cid] for cid in ranked if cid in by_id][:limit]


_create_lock = threading.Lock()


@lru_cache(maxsize=1)
def _shared_index() -> ClauseIndex:
    return ClauseIndex(VECTOR_DIR, embeddings.embed_passages, embeddings.embed_query)


def get_clause_index() -> ClauseIndex:
    with _create_lock:
        return _shared_index()
