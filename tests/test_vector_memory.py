"""Tests for lazy/non-blocking VectorMemory behavior."""

import sys
import types
from pathlib import Path

from Memory.vector_memory import VectorMemory


class _FakeCollection:
    def __init__(self):
        self.docs = []

    def count(self):
        return len(self.docs)

    def upsert(self, ids, documents, metadatas, embeddings):
        for i, d, m, e in zip(ids, documents, metadatas, embeddings):
            self.docs.append((i, d, m, e))

    def query(self, query_embeddings, n_results, where=None, include=None):
        if not self.docs:
            return {"documents": [[]], "metadatas": [[]], "distances": [[]], "ids": [[]]}
        top = self.docs[:n_results]
        return {
            "documents": [[x[1] for x in top]],
            "metadatas": [[x[2] for x in top]],
            "distances": [[0.1 for _ in top]],
            "ids": [[x[0] for x in top]],
        }


class _FakeEmbedder:
    def encode(self, texts, normalize_embeddings=True):
        class _Arr(list):
            def tolist(self):
                return list(self)

        return _Arr([[0.5, 0.5, 0.5] for _ in texts])


def test_vector_memory_lazy_warmup_and_async_store(tmp_path: Path, monkeypatch):
    fake_col = _FakeCollection()

    fake_chromadb = types.ModuleType("chromadb")
    fake_chromadb.PersistentClient = lambda path, settings=None: types.SimpleNamespace(
        get_or_create_collection=lambda name, metadata=None: fake_col,
        delete_collection=lambda name: fake_col.docs.clear(),
    )
    fake_chromadb_cfg = types.ModuleType("chromadb.config")
    fake_chromadb_cfg.Settings = lambda **kw: kw
    fake_st = types.ModuleType("sentence_transformers")
    fake_st.SentenceTransformer = lambda *a, **kw: _FakeEmbedder()

    monkeypatch.setitem(sys.modules, "chromadb", fake_chromadb)
    monkeypatch.setitem(sys.modules, "chromadb.config", fake_chromadb_cfg)
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_st)

    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(
        f"memory:\n  vector:\n    enabled: true\n    persist_dir: {tmp_path / 'chroma'}\n",
        encoding="utf-8",
    )

    vm = VectorMemory(str(cfg_path), eager=True)
    assert vm.is_ready
    assert vm.search("hi") == []  # Empty collection short-circuits before embed

    vm.store_turn_async("user", "hello world", provider="gemini", model="flash")
    vm.flush(timeout=2.0)

    assert vm.count == 1
    results = vm.search("hello", wait=True)
    assert len(results) == 1
    assert results[0].text == "hello world"


def test_vector_memory_nonblocking_while_warming(tmp_path: Path):
    cfg_path = tmp_path / "cfg_slow.yaml"
    cfg_path.write_text(
        f"memory:\n  vector:\n    enabled: true\n    persist_dir: {tmp_path / 'chroma2'}\n",
        encoding="utf-8",
    )
    vm = VectorMemory.__new__(VectorMemory)
    vm._enabled = True
    vm._collection = None
    vm._embedder = None
    assert not vm.is_ready
    assert vm.recall("hi", wait=False) == ""

