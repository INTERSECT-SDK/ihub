"""Run one PostgreSQL readiness query using connection parameters from stdin."""

import json
import sys

import psycopg


def main() -> None:
    """Exit successfully after the query completes and the connection closes."""
    args, kwargs = json.load(sys.stdin)
    with psycopg.connect(*args, **kwargs, autocommit=True) as connection:
        connection.execute("SELECT 1")


if __name__ == "__main__":
    main()
