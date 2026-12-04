"""Backend test configuration.

Configures the environment *before* any ``app`` module is imported so the
Pydantic ``Settings`` singleton and the SQLAlchemy engine are built against
deterministic, offline test backends:

* ``DATABASE_URL=sqlite:///:memory:``  — no MySQL server required
* ``RAG_STORE=memory``                 — in-process vector store, no Chroma
* ``EMBEDDING_PROVIDER=hash``          — offline char-ngram embeddings
* ``ANTHROPIC_API_KEY=""``             — forces the NullLLM fallback path
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Environment (must run before any ``app`` import)
# ---------------------------------------------------------------------------
os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["RAG_STORE"] = "memory"
os.environ["EMBEDDING_PROVIDER"] = "hash"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["EMBEDDING_API_KEY"] = ""
os.environ["MOCK_EXTERNAL_SERVICES"] = "true"

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
