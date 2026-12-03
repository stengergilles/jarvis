"""Public entry point for document-scoped Wikipedia ingestion."""
from __future__ import annotations

from wikipedia_fetch import fetch_wikipedia, read_wikipedia

__all__ = ["fetch_wikipedia", "read_wikipedia"]
