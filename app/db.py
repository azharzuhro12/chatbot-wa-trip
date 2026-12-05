from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings


@contextmanager
def get_connection() -> Iterator[psycopg.Connection[dict[str, Any]]]:
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured.")

    # prepare_threshold=None ensures compatibility with Supabase/Neon transaction poolers.
    with psycopg.connect(
        settings.database_url,
        row_factory=dict_row,
        prepare_threshold=None,
        connect_timeout=10,
    ) as conn:
        yield conn


def is_duplicate_message(wa_message_id: str) -> bool:
    if not wa_message_id:
        return False
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM messages WHERE wa_message_id = %s LIMIT 1",
                (wa_message_id,),
            )
            return cur.fetchone() is not None


def save_message(
    user_phone: str,
    role: str,
    content: str,
    wa_message_id: str | None = None,
) -> bool:
    """Insert a message row. Returns False if wa_message_id already exists."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            if wa_message_id:
                cur.execute(
                    """
                    INSERT INTO messages (wa_message_id, user_phone, role, content)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (wa_message_id) DO NOTHING
                    RETURNING id
                    """,
                    (wa_message_id, user_phone, role, content),
                )
                inserted = cur.fetchone() is not None
                conn.commit()
                return inserted

            cur.execute(
                """
                INSERT INTO messages (user_phone, role, content)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (user_phone, role, content),
            )
            conn.commit()
            return True


def get_recent_messages(user_phone: str, limit: int = 4) -> list[dict[str, str]]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT role, content
                FROM messages
                WHERE user_phone = %s
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                (user_phone, limit),
            )
            rows = cur.fetchall()
    rows.reverse()
    return [{"role": str(r["role"]), "content": str(r["content"])} for r in rows]


def save_lead(
    user_phone: str,
    destination: str | None,
    pax: int | None,
    travel_date: str | None,
    notes: str | None,
) -> int:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO leads (user_phone, destination, pax, travel_date, notes)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (user_phone, destination, pax, travel_date, notes),
            )
            row = cur.fetchone()
            conn.commit()
            return int(row["id"]) if row else 0


def list_leads(limit: int = 50) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 500))
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, user_phone, destination, pax, travel_date, notes, created_at
                FROM leads
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                (safe_limit,),
            )
            rows = cur.fetchall()

    result: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        if item.get("created_at") is not None:
            item["created_at"] = item["created_at"].isoformat()
        result.append(item)
    return result


def log_usage(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
    latency_ms: int,
) -> None:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO usage_log (model, input_tokens, output_tokens, cost_usd, latency_ms)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (model, int(input_tokens), int(output_tokens), float(cost_usd), int(latency_ms)),
            )
            conn.commit()


def get_usage_stats() -> dict[str, Any]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*)::INTEGER AS total_calls,
                    COALESCE(SUM(input_tokens), 0)::INTEGER AS total_input_tokens,
                    COALESCE(SUM(output_tokens), 0)::INTEGER AS total_output_tokens,
                    COALESCE(SUM(cost_usd), 0.0)::DOUBLE PRECISION AS total_cost_usd,
                    COALESCE(AVG(latency_ms), 0.0)::DOUBLE PRECISION AS avg_latency_ms
                FROM usage_log
                """
            )
            row = cur.fetchone() or {}

    return {
        "total_calls": int(row.get("total_calls", 0)),
        "total_input_tokens": int(row.get("total_input_tokens", 0)),
        "total_output_tokens": int(row.get("total_output_tokens", 0)),
        "total_cost_usd": round(float(row.get("total_cost_usd", 0.0)), 6),
        "avg_latency_ms": round(float(row.get("avg_latency_ms", 0.0)), 2),
    }

