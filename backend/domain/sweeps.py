from core.errors import DomainError

from domain import blind_store, registry


def record(conn, session_id, direction, sweep):
    current = registry.session(conn, session_id, lock=True)
    registry.working(current)
    values = [point.rpm for point in sweep.points]
    by_speed = sorted(values)
    expected_order = by_speed if direction == "up" else by_speed[::-1]
    if values != expected_order or len(set(values)) != len(values):
        raise DomainError(422, "The measured staircase must follow its physical travel direction")
    if by_speed[0] != 0 or by_speed[-1] != current["top_rpm"]:
        raise DomainError(422, "The staircase needs both zero and the dial range endpoint")
    if max(b - a for a, b in zip(by_speed, by_speed[1:])) * 4 > current["top_rpm"]:
        raise DomainError(422, "The staircase has a gap greater than one quarter of the dial range")
    if any(row.angle_deg > current["sweep_deg"] for row in sweep.points):
        raise DomainError(422, "A measured needle angle exceeds the face arc")

    # A supplementary batch may never measure a speed that any card has occupied:
    # the blind speeds must stay outside the survey grid forever. The check runs
    # under the session lock, so it is linearized against card issuance; a collision
    # rejects the ENTIRE batch (nothing is inserted and the revision does not move).
    occupied = blind_store.card_used_rpms(conn, session_id)
    collided = sorted(set(values) & occupied)
    if collided:
        raise DomainError(
            409,
            "Whole batch returned: these speeds were already assigned to a blind card: "
            + ", ".join(str(rpm) for rpm in collided),
        )

    revision = current["revision"] + 1
    sweep_id = conn.execute(
        "INSERT INTO sweep_sets(session_id,revision,direction,asset_note) VALUES (%s,%s,%s,%s) RETURNING id",
        (session_id, revision, direction, sweep.asset_note),
    ).fetchone()["id"]
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO sweep_readings(set_id,rpm,angle_deg,source) VALUES (%s,%s,%s,%s)",
                           [(sweep_id, p.rpm, p.angle_deg, p.source) for p in sweep.points])
    conn.execute("UPDATE dial_sessions SET revision=%s WHERE id=%s", (revision, session_id))
    # The staircase changed: every still-unsubmitted card of this calibration is dead;
    # a later observation on it is archived with the card instead of being graded.
    invalidated = blind_store.invalidate_open(conn, session_id)
    return {"set_id": sweep_id, "revision": revision, "direction": direction,
            "count": len(sweep.points), "invalidated_cards": invalidated}


def at_revision(conn, session_id, revision):
    by_direction = conn.execute(
        "SELECT DISTINCT ON (direction) id,direction FROM sweep_sets "
        "WHERE session_id=%s AND revision<=%s ORDER BY direction,revision DESC",
        (session_id, revision),
    ).fetchall()
    return {
        row["direction"]: conn.execute(
            "SELECT rpm,angle_deg,source FROM sweep_readings WHERE set_id=%s ORDER BY rpm", (row["id"],),
        ).fetchall()
        for row in by_direction
    }
