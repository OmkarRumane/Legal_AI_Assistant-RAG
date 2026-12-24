"""Offline stand-in for the embedding model: hashed bag of words."""

import re
import zlib

SIZE = 256


def embed_query(text: str) -> list[float]:
    vector = [0.0] * SIZE
    for word in re.findall(r"[a-z]+", text.lower()):
        vector[zlib.crc32(word.encode()) % SIZE] += 1.0
    vector[0] += 0.01
    return vector


def embed_passages(texts: list[str]) -> list[list[float]]:
    return [embed_query(t) for t in texts]
