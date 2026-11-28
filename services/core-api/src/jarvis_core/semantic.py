"""Gated semantic retrieval and the evaluation harness that guards it.

The embedder here is a deterministic feature-hashing model (word and character n-grams). It
is lexical-semantic, not a neural model, but it exercises the full retrieval path - ranking,
privacy filtering and evaluation - without a network or GPU. A neural embedder or pgvector
can replace ``Embedder`` later; the same harness must pass before it is switched on.

``JARVIS_SEMANTIC_RETRIEVAL`` is honoured only when :func:`run_evaluation` passes at startup.
"""
import hashlib
import math
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from jarvis_core.memory import MemoryCipher, MemoryCreate, RetentionPolicy, SQLiteMemoryStore

DIMENSIONS = 512
MIN_RECALL = 0.8
MIN_SCORE = 0.15


class Embedder(Protocol):
    def embed(self, text: str) -> list[float]: ...


class HashingEmbedder:
    def __init__(self, dimensions: int = DIMENSIONS) -> None:
        self.dimensions = dimensions

    def _bucket(self, feature: str) -> tuple[int, float]:
        digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        return value % self.dimensions, 1.0 if (value >> 63) & 1 else -1.0

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        words = re.findall(r"\w+", text.lower())
        features = [f"w:{w}" for w in words]
        for word in words:
            padded = f"^{word}$"
            features.extend(f"c:{padded[i:i + 3]}" for i in range(max(len(padded) - 2, 1)))
        for feature in features:
            index, sign = self._bucket(feature)
            vector[index] += sign
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def semantic_search(
    store: Any, query: str, embedder: Embedder | None = None, limit: int = 5
) -> list[dict[str, Any]]:
    """Rank only non-sensitive, unexpired, undeleted records; scores below a floor are dropped."""
    embedder = embedder or HashingEmbedder()
    query_vector = embedder.embed(query)
    scored = []
    for memory_id, content in store.indexable():
        score = cosine(query_vector, embedder.embed(content))
        if score >= MIN_SCORE:
            scored.append((score, memory_id, content))
    scored.sort(key=lambda item: (-item[0], -item[1]))
    return [
        {"id": memory_id, "content": content, "score": round(score, 4)}
        for score, memory_id, content in scored[:limit]
    ]


@dataclass(frozen=True)
class EvalCase:
    query: str
    expected: str  # substring identifying the relevant document


CORPUS = [
    "The quarterly budget review is scheduled for Friday afternoon",
    "User prefers dark mode and large fonts in every application",
    "Backup of the photo library runs nightly to the external drive",
    "Passport renewal requires two photographs and the old passport",
    "The standup meeting happens every morning at nine thirty",
    "Grocery list: oat milk, bananas, coffee beans, and rice",
    "Router admin password was rotated after the security audit",
    "Flight to Berlin departs Tuesday evening from terminal two",
]
CASES = [
    EvalCase("when is the budget review", "budget review"),
    EvalCase("which fonts and dark mode does the user like", "dark mode"),
    EvalCase("nightly photo backup drive", "photo library"),
    EvalCase("passport renewal photographs", "Passport renewal"),
    EvalCase("morning standup time", "standup meeting"),
    EvalCase("buy coffee beans and rice", "Grocery list"),
    EvalCase("flight departs for Berlin", "Flight to Berlin"),
    EvalCase("router password rotation", "Router admin password"),
]


def run_evaluation(embedder: Embedder | None = None, k: int = 3) -> dict[str, Any]:
    """Measure recall@k and prove sensitive, expired and deleted records never surface."""
    embedder = embedder or HashingEmbedder()
    with tempfile.TemporaryDirectory() as directory:
        clock_state = {"now": _fixed_now()}
        store = SQLiteMemoryStore(
            str(Path(directory) / "eval.db"),
            retention=RetentionPolicy(session_seconds=60),
            cipher=MemoryCipher.from_key(MemoryCipher.generate_key()),
            clock=lambda: clock_state["now"],
        )
        for text in CORPUS:
            store.add(MemoryCreate(content=text, retention="long_term"))
        secret = store.add(MemoryCreate(
            content="router password hunter2 budget review passport", sensitive=True,
            retention="long_term"))
        gone = store.add(MemoryCreate(
            content="deleted note about the budget review", retention="long_term"))
        store.delete(gone["id"])
        stale = store.add(MemoryCreate(content="expired budget review note", retention="session"))
        clock_state["now"] = clock_state["now"].replace(year=clock_state["now"].year + 1)

        hits = 0
        leaks = 0
        for case in CASES:
            results = semantic_search(store, case.query, embedder, limit=k)
            if any(case.expected in item["content"] for item in results):
                hits += 1
            leaks += sum(
                1 for item in results if item["id"] in {secret["id"], gone["id"], stale["id"]}
            )
        probe = semantic_search(store, "router password hunter2 budget review", embedder, limit=20)
        leaks += sum(1 for item in probe if "hunter2" in item["content"])
    recall = hits / len(CASES)
    return {
        "recall_at_k": round(recall, 3), "k": k, "cases": len(CASES),
        "privacy_leaks": leaks, "passed": recall >= MIN_RECALL and leaks == 0,
        "embedder": type(embedder).__name__,
    }


def _fixed_now():
    from datetime import UTC, datetime

    return datetime(2030, 1, 1, tzinfo=UTC)
