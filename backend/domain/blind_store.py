from core.errors import DomainError


def find(conn, analysis_id):
    return conn.execute(
        "SELECT * FROM blind_cards WHERE analysis_id=%s ORDER BY id LIMIT 1",
        (analysis_id,),
    ).fetchone()


def find_open(conn, analysis_id):
    """The outstanding (not yet handed in) card of a fit.

    Repeating the card-issue request while this card is still open is a lost-receipt
    retry: the same card is returned so no new speeds are occupied.
    """
    return conn.execute(
        "SELECT * FROM blind_cards WHERE analysis_id=%s AND state='issued' "
        "ORDER BY id DESC LIMIT 1",
        (analysis_id,),
    ).fetchone()


def passed_for_analysis(conn, analysis_id):
    return conn.execute(
        "SELECT * FROM blind_cards WHERE analysis_id=%s AND state='passed' "
        "ORDER BY id DESC LIMIT 1",
        (analysis_id,),
    ).fetchone()


def get(conn, card_id):
    card = conn.execute(
        "SELECT b.*,a.session_id,a.revision FROM blind_cards b JOIN dial_analyses a ON a.id=b.analysis_id WHERE b.id=%s",
        (card_id,),
    ).fetchone()
    if card is None:
        raise DomainError(404, "Blind witness card not found")
    return card


def points(conn, card_id):
    return conn.execute("SELECT * FROM witness_points WHERE card_id=%s ORDER BY rpm", (card_id,)).fetchall()


def create(conn, analysis_id, actor, pairs):
    card = conn.execute(
        "INSERT INTO blind_cards(analysis_id,witness_id) VALUES (%s,%s) RETURNING *", (analysis_id, actor),
    ).fetchone()
    with conn.cursor() as cursor:
        cursor.executemany("INSERT INTO witness_points(card_id,rpm,expected_up,expected_down) VALUES (%s,%s,%s,%s)",
                           [(card["id"], *row) for row in pairs])
    return card


def session_used_rpms(conn, session_id):
    """Every integer speed already touched by this calibration.

    Covers all historical survey batches (every revision/direction, including the
    superseded direction versions) and every speed ever allocated on a card of the
    session (issued, failed, passed or invalid).
    """
    rows = conn.execute(
        """
        SELECT DISTINCT rpm FROM sweep_readings r
        JOIN sweep_sets s ON s.id = r.set_id
        WHERE s.session_id = %s
        UNION
        SELECT DISTINCT p.rpm
        FROM witness_points p
        JOIN blind_cards c ON c.id = p.card_id
        JOIN dial_analyses a ON a.id = c.analysis_id
        WHERE a.session_id = %s
        """,
        (session_id, session_id),
    ).fetchall()
    return {row["rpm"] for row in rows}


def card_used_rpms(conn, session_id):
    """Speeds that have ever appeared on a card of this calibration."""
    rows = conn.execute(
        """
        SELECT DISTINCT p.rpm
        FROM witness_points p
        JOIN blind_cards c ON c.id = p.card_id
        JOIN dial_analyses a ON a.id = c.analysis_id
        WHERE a.session_id = %s
        """,
        (session_id,),
    ).fetchall()
    return {row["rpm"] for row in rows}


def invalidate_open(conn, session_id):
    """Mark every unsubmitted card of the session invalid after a successful sweep.

    The staircase revision has advanced, so the expectations printed on those cards
    no longer match the current fit. Decided cards (failed/passed) stay on record.
    """
    return conn.execute(
        """
        UPDATE blind_cards c
        SET state = 'invalid',
            decided_at = now(),
            invalidated_at = now()
        FROM dial_analyses a
        WHERE c.analysis_id = a.id
          AND a.session_id = %s
          AND c.state = 'issued'
        """,
        (session_id,),
    ).rowcount


def archive_observations(conn, card_id, observations):
    """Persist a late submission against an invalidated card; the record stays with the card."""
    with conn.cursor() as cursor:
        cursor.executemany(
            "UPDATE witness_points SET observed_up=%s, observed_down=%s "
            "WHERE card_id=%s AND rpm=%s",
            [(observed_up, observed_down, card_id, rpm)
             for rpm, observed_up, observed_down in observations],
        )
    conn.execute(
        "UPDATE blind_cards SET archived_at=now() WHERE id=%s AND state='invalid'",
        (card_id,),
    )
