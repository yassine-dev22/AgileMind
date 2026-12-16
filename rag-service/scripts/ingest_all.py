"""
CLI utility to run initial or full backfill ingestion of AgileMind PostgreSQL records
into the pgvector `document_chunks` table.

Usage:
    python -m scripts.ingest_all
    python -m scripts.ingest_all --project-id 1
"""
import argparse
import json
import sys
from app.ingestion import run_initial_ingestion


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest AgileMind PostgreSQL entities into pgvector.")
    parser.add_argument("--project-id", type=int, default=None, help="Optional project_id filter")
    args = parser.parse_args()

    try:
        summary = run_initial_ingestion(project_id=args.project_id)
        print(json.dumps(summary, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
