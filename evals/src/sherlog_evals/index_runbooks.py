from __future__ import annotations

import argparse
from pathlib import Path

from sherlog.memory.semantic import (
    DEFAULT_DB_URL,
    PgVectorRunbookStore,
    ServiceGraphMemory,
    chunk_markdown_runbooks,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RUNBOOKS_DIR = REPO_ROOT / "data" / "runbooks"
DEFAULT_SERVICE_GRAPH = REPO_ROOT / "data" / "memory" / "service_graph.json"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Index markdown runbooks and service graph into Postgres + pgvector."
    )
    parser.add_argument("--db-url", type=str, default=DEFAULT_DB_URL)
    parser.add_argument("--runbooks-dir", type=Path, default=DEFAULT_RUNBOOKS_DIR)
    parser.add_argument("--service-graph", type=Path, default=DEFAULT_SERVICE_GRAPH)
    args = parser.parse_args()

    chunks = chunk_markdown_runbooks(args.runbooks_dir)
    print(f"Chunked {len(chunks)} semantic sections from {args.runbooks_dir}", flush=True)

    store = PgVectorRunbookStore(db_url=args.db_url)
    upserted = store.upsert_chunks(chunks)
    print(f"Upserted {upserted} runbook chunks into pgvector ({args.db_url})", flush=True)

    graph = ServiceGraphMemory.from_json(args.service_graph)
    synced = graph.sync_to_postgres(db_url=args.db_url)
    print(f"Synced {synced} services into service_graph table", flush=True)


if __name__ == "__main__":
    main()
