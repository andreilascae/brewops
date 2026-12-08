"""Read and write queries. All timestamps are naive local time strings."""

import sqlite3
from datetime import datetime, timedelta
from typing import Any


def get_machines(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT id, name, floor, has_telemetry FROM machines ORDER BY id")
    return [dict(r) | {"has_telemetry": bool(r["has_telemetry"])} for r in rows]


def get_machine(conn: sqlite3.Connection, machine_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, name, floor, has_telemetry FROM machines WHERE id = ?", (machine_id,)
    ).fetchone()
    if row is None:
        return None
    return dict(row) | {"has_telemetry": bool(row["has_telemetry"])}


def get_drink_types(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT id, name, label FROM drink_types ORDER BY id")
    return [dict(r) for r in rows]


def drink_type_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM drink_types WHERE name = ?", (name,)).fetchone()
    return row is not None


def insert_brew(
    conn: sqlite3.Connection,
    machine_id: int,
    drink_type: str,
    timestamp: str,
    duration_s: float,
    temp_c: float,
    source: str,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO brew_events (machine_id, drink_type, timestamp, duration_s, temp_c, source)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (machine_id, drink_type, timestamp, duration_s, temp_c, source),
    )
    return cur.lastrowid


def insert_maintenance(
    conn: sqlite3.Connection,
    machine_id: int,
    type: str,
    timestamp: str,
    note: str | None = None,
    error_code: str | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO maintenance_events (machine_id, type, timestamp, note, error_code)
        VALUES (?, ?, ?, ?, ?)
        """,
        (machine_id, type, timestamp, note, error_code),
    )
    return cur.lastrowid


def get_stats(conn: sqlite3.Connection, start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """Dashboard numbers: totals, per-drink, per-day.

    Args:
        conn: Database connection
        start: Inclusive start date as 'YYYY-MM-DD', or None for open-ended
        end: Inclusive end date as 'YYYY-MM-DD', or None for open-ended
    """
    # Convert to half-open timestamp range [lo, hi)
    lo = None
    hi = None
    if start:
        lo = f"{start} 00:00:00"
    if end:
        hi = (datetime.strptime(end, "%Y-%m-%d").date() + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")

    def _build_condition(prefix: str = "be") -> tuple[str, list]:
        """Build WHERE/ON fragment and params for timestamp range.

        Args:
            prefix: Table alias prefix (e.g., 'be' or '' for unaliased)
        """
        col = f"{prefix}.timestamp" if prefix else "timestamp"
        if lo is None and hi is None:
            return "", []
        elif lo is not None and hi is not None:
            return f"{col} >= ? AND {col} < ?", [lo, hi]
        elif lo is not None:
            return f"{col} >= ?", [lo]
        else:  # hi is not None
            return f"{col} < ?", [hi]

    cond_join, params_join = _build_condition("be")
    cond_where, params_where = _build_condition("")

    # total_brews: add WHERE condition
    if cond_where:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM brew_events WHERE {cond_where}", params_where).fetchone()["n"]
    else:
        total = conn.execute("SELECT COUNT(*) AS n FROM brew_events").fetchone()["n"]

    # per_drink: put condition in LEFT JOIN ON clause (not WHERE)
    if cond_join:
        per_drink = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT dt.name, dt.label, COUNT(be.id) AS count
                FROM drink_types dt
                LEFT JOIN brew_events be ON be.drink_type = dt.name AND {cond_join}
                GROUP BY dt.id
                ORDER BY dt.id
                """,
                params_join
            )
        ]
    else:
        per_drink = [
            dict(r)
            for r in conn.execute(
                """
                SELECT dt.name, dt.label, COUNT(be.id) AS count
                FROM drink_types dt
                LEFT JOIN brew_events be ON be.drink_type = dt.name
                GROUP BY dt.id
                ORDER BY dt.id
                """
            )
        ]

    # per_day: add WHERE condition before GROUP BY
    if cond_where:
        per_day_rows = conn.execute(
            f"""
            SELECT DATE(timestamp) AS day, COUNT(*) AS count
            FROM brew_events
            WHERE {cond_where}
            GROUP BY DATE(timestamp)
            ORDER BY day
            """,
            params_where
        ).fetchall()
    else:
        per_day_rows = conn.execute(
            """
            SELECT DATE(timestamp) AS day, COUNT(*) AS count
            FROM brew_events
            GROUP BY DATE(timestamp)
            ORDER BY day
            """
        ).fetchall()

    per_day = [dict(r) for r in per_day_rows]

    # Zero-fill days when both bounds are given
    if start and end:
        start_date = datetime.strptime(start, "%Y-%m-%d").date()
        end_date = datetime.strptime(end, "%Y-%m-%d").date()
        per_day_dict = {r["day"]: r["count"] for r in per_day}
        per_day = []
        current = start_date
        while current <= end_date:
            day_str = current.strftime("%Y-%m-%d")
            per_day.append({"day": day_str, "count": per_day_dict.get(day_str, 0)})
            current += timedelta(days=1)

    return {
        "total_brews": total,
        "per_drink": per_drink,
        "per_day": per_day,
        "range": {"start": start, "end": end},
    }


def get_machine_health(conn: sqlite3.Connection, machine_id: int) -> dict[str, Any] | None:
    """Machine card: brew activity plus maintenance history."""
    machine = get_machine(conn, machine_id)
    if machine is None:
        return None
    brews = conn.execute(
        """
        SELECT COUNT(*) AS count, MAX(timestamp) AS last_brew
        FROM brew_events WHERE machine_id = ?
        """,
        (machine_id,),
    ).fetchone()
    last_maintenance = conn.execute(
        """
        SELECT type, timestamp, note, error_code
        FROM maintenance_events
        WHERE machine_id = ? AND type != 'error'
        ORDER BY timestamp DESC LIMIT 1
        """,
        (machine_id,),
    ).fetchone()
    recent_errors = [
        dict(r)
        for r in conn.execute(
            """
            SELECT timestamp, error_code, note
            FROM maintenance_events
            WHERE machine_id = ? AND type = 'error'
            ORDER BY timestamp DESC LIMIT 5
            """,
            (machine_id,),
        )
    ]
    # Most-brewed drink; ties go to the alphabetically-first drink key.
    specialty = conn.execute(
        """
        SELECT dt.name, dt.label, COUNT(*) AS count
        FROM brew_events be
        JOIN drink_types dt ON dt.name = be.drink_type
        WHERE be.machine_id = ?
        GROUP BY dt.id
        ORDER BY count DESC, dt.name ASC
        LIMIT 1
        """,
        (machine_id,),
    ).fetchone()
    return machine | {
        "brew_count": brews["count"],
        "last_brew": brews["last_brew"],
        "last_maintenance": dict(last_maintenance) if last_maintenance else None,
        "recent_errors": recent_errors,
        "specialty": dict(specialty) if specialty else None,
    }
