import pytest

from brewops.db.connection import connect
from brewops.db.queries import (
    get_drink_types,
    get_machine_health,
    get_machines,
    get_stats,
    insert_brew,
    insert_maintenance,
)
from brewops.db.schema import init_db, reset_db


@pytest.fixture
def conn(tmp_path):
    conn = connect(tmp_path / "test.db")
    init_db(conn)
    yield conn
    conn.close()


def test_init_is_idempotent(conn):
    init_db(conn)
    init_db(conn)
    assert len(get_machines(conn)) == 4
    assert len(get_drink_types(conn)) == 6


def test_reference_data_seeded(conn):
    machines = {m["name"]: m for m in get_machines(conn)}
    assert "Bertha (3rd floor)" in machines
    assert machines["Old Faithful (2nd floor)"]["has_telemetry"] is False
    drinks = {d["name"] for d in get_drink_types(conn)}
    assert "espresso" in drinks


def test_stats_math(conn):
    insert_brew(conn, 1, "espresso", "2026-06-01 08:00:00", 27.5, 92.0, "csv")
    insert_brew(conn, 1, "espresso", "2026-06-01 09:00:00", 26.0, 91.5, "csv")
    insert_brew(conn, 2, "latte", "2026-06-02 10:00:00", 44.0, 88.0, "csv")
    insert_brew(conn, 3, "lungo", "2026-06-02 11:00:00", 38.0, 90.0, "manual")
    conn.commit()

    stats = get_stats(conn)
    assert stats["total_brews"] == 4
    per_drink = {d["name"]: d["count"] for d in stats["per_drink"]}
    assert per_drink["espresso"] == 2
    assert per_drink["latte"] == 1
    assert per_drink["cappuccino"] == 0
    per_day = {d["day"]: d["count"] for d in stats["per_day"]}
    assert per_day == {"2026-06-01": 2, "2026-06-02": 2}


def test_machine_health(conn):
    insert_brew(conn, 4, "espresso", "2026-06-01 08:00:00", 27.0, 92.0, "csv")
    insert_maintenance(conn, 4, "descale", "2026-06-03 18:00:00", note="quarterly descale")
    insert_maintenance(conn, 4, "error", "2026-06-04 09:15:00", error_code="E42")
    conn.commit()

    health = get_machine_health(conn, 4)
    assert health["brew_count"] == 1
    assert health["last_brew"] == "2026-06-01 08:00:00"
    assert health["last_maintenance"]["type"] == "descale"
    assert health["recent_errors"][0]["error_code"] == "E42"
    assert health["specialty"]["label"] == "Espresso"


def test_machine_specialty_tie_break_and_no_brews(conn):
    insert_brew(conn, 2, "latte", "2026-06-01 08:00:00", 44.0, 88.0, "csv")
    insert_brew(conn, 2, "americano", "2026-06-01 09:00:00", 35.0, 90.0, "csv")
    conn.commit()

    assert get_machine_health(conn, 2)["specialty"]["name"] == "americano"
    assert get_machine_health(conn, 3)["specialty"] is None


def test_machine_health_unknown_machine(conn):
    assert get_machine_health(conn, 999) is None


def test_reset_db_clears_events(conn):
    insert_brew(conn, 1, "espresso", "2026-06-01 08:00:00", 27.0, 92.0, "csv")
    conn.commit()
    reset_db(conn)
    assert get_stats(conn)["total_brews"] == 0
    assert len(get_machines(conn)) == 4


def test_stats_date_range(conn):
    insert_brew(conn, 1, "espresso", "2026-06-01 08:00:00", 27.0, 92.0, "csv")
    insert_brew(conn, 1, "espresso", "2026-06-02 09:00:00", 26.0, 91.5, "csv")
    insert_brew(conn, 1, "espresso", "2026-06-05 10:00:00", 27.5, 92.0, "csv")
    conn.commit()

    stats = get_stats(conn, "2026-06-02", "2026-06-02")
    assert stats["total_brews"] == 1


def test_stats_end_date_is_inclusive(conn):
    insert_brew(conn, 1, "espresso", "2026-06-02 17:30:00", 27.0, 92.0, "csv")
    insert_brew(conn, 1, "espresso", "2026-06-03 00:00:00", 26.0, 91.5, "csv")
    conn.commit()

    stats = get_stats(conn, "2026-06-02", "2026-06-02")
    assert stats["total_brews"] == 1


def test_stats_range_keeps_all_drinks(conn):
    insert_brew(conn, 1, "espresso", "2026-06-01 08:00:00", 27.0, 92.0, "csv")
    insert_brew(conn, 1, "espresso", "2026-06-02 09:00:00", 26.0, 91.5, "csv")
    conn.commit()

    stats = get_stats(conn, "2026-06-01", "2026-06-02")
    per_drink = {d["name"]: d["count"] for d in stats["per_drink"]}
    assert len(stats["per_drink"]) == 6
    assert per_drink["espresso"] == 2
    assert per_drink["cappuccino"] == 0


def test_stats_range_zero_fills_days(conn):
    insert_brew(conn, 1, "espresso", "2026-06-01 08:00:00", 27.0, 92.0, "csv")
    insert_brew(conn, 1, "espresso", "2026-06-05 10:00:00", 27.5, 92.0, "csv")
    conn.commit()

    stats = get_stats(conn, "2026-06-01", "2026-06-05")
    assert len(stats["per_day"]) == 5
    per_day = {d["day"]: d["count"] for d in stats["per_day"]}
    assert per_day["2026-06-01"] == 1
    assert per_day["2026-06-02"] == 0
    assert per_day["2026-06-03"] == 0
    assert per_day["2026-06-04"] == 0
    assert per_day["2026-06-05"] == 1


def test_stats_open_ended(conn):
    insert_brew(conn, 1, "espresso", "2026-06-01 08:00:00", 27.0, 92.0, "csv")
    insert_brew(conn, 1, "espresso", "2026-06-02 09:00:00", 26.0, 91.5, "csv")
    insert_brew(conn, 1, "espresso", "2026-06-05 10:00:00", 27.5, 92.0, "csv")
    conn.commit()

    # Only start given
    stats = get_stats(conn, "2026-06-02", None)
    assert stats["total_brews"] == 2
    assert len(stats["per_day"]) == 2  # Not zero-filled: only 06-02 and 06-05
    per_day_days = {d["day"] for d in stats["per_day"]}
    assert per_day_days == {"2026-06-02", "2026-06-05"}

    # Only end given
    stats = get_stats(conn, None, "2026-06-02")
    assert stats["total_brews"] == 2
    assert len(stats["per_day"]) == 2  # Not zero-filled: only 06-01 and 06-02


def test_stats_empty_range(conn):
    insert_brew(conn, 1, "espresso", "2026-06-01 08:00:00", 27.0, 92.0, "csv")
    conn.commit()

    stats = get_stats(conn, "2026-06-10", "2026-06-15")
    assert stats["total_brews"] == 0
    per_drink = {d["name"]: d["count"] for d in stats["per_drink"]}
    assert all(count == 0 for count in per_drink.values())
    # Zero-filled from 06-10 to 06-15
    assert len(stats["per_day"]) == 6
    assert all(d["count"] == 0 for d in stats["per_day"])
