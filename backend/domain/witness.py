from core.errors import DomainError

from domain import analysis_store, blind_store, dial_curve, registry


def _serialize(card, readings, actor):
    if card["witness_id"] != actor:
        raise DomainError(403, "Only the assigned witness may handle this blind card")
    # Before the paper is handed in the card carries speeds only: no fitted or
    # expected angles. A decided card (failed/passed) shows its record; an invalid
    # card shows the archived late record once the late submission has been filed.
    reveal = card["state"] in ("failed", "passed") or (
        card["state"] == "invalid" and card.get("archived_at") is not None
    )
    if reveal:
        points = readings
    else:
        points = [{"rpm": x["rpm"]} for x in readings]
    return {**card, "points": points}


def view(conn, card_id, actor):
    card = blind_store.get(conn, card_id)
    readings = blind_store.points(conn, card_id)
    return _serialize(card, readings, actor)


def start(conn, session_id, actor):
    session = registry.session(conn, session_id, lock=True)
    registry.working(session)
    if actor == session["assembler_id"]:
        raise DomainError(403, "The instrument assembler cannot be its blind witness")
    fit = analysis_store.for_revision(conn, session_id, session["revision"])
    if not fit or fit["state"] != "usable":
        raise DomainError(409, "Both directional curves must meet the display tolerance before issuing a blind card")
    # Lost-receipt retry: the outstanding card for this fit is returned unchanged,
    # so a retry never occupies a fresh pair of speeds.
    open_card = blind_store.find_open(conn, fit["id"])
    if open_card is not None:
        return view(conn, open_card["id"], actor)
    knots = analysis_store.knots(conn, fit["id"])
    used_rpms = blind_store.session_used_rpms(conn, session_id)
    pairs = dial_curve.select_blind_points(
        session["top_rpm"], used_rpms, knots["up"], knots["down"],
    )
    card = blind_store.create(conn, fit["id"], actor, pairs)
    return view(conn, card["id"], actor)


def _validate_inputs(card, session, readings, inputs):
    entered = {point.rpm: point for point in inputs}
    wanted = {p["rpm"] for p in readings}
    if set(entered) != wanted:
        raise DomainError(422, "Submit both assigned intermediate speeds in one blind reading")
    for point in readings:
        measured = entered[point["rpm"]]
        if max(measured.observed_up, measured.observed_down) > session["sweep_deg"]:
            raise DomainError(422, "Observed blind point exceeds the dial arc")
    return entered


def _archive_late(conn, card, session, readings, inputs, actor):
    # The card was invalidated by a successful supplementary sweep before this
    # submission arrived. The late readings are stored with the card as an archive
    # record; they never affect the current fit or the release state.
    entered = _validate_inputs(card, session, readings, inputs)
    blind_store.archive_observations(
        conn, card["id"],
        [(point["rpm"], entered[point["rpm"]].observed_up, entered[point["rpm"]].observed_down)
         for point in readings],
    )
    return view(conn, card["id"], actor)


def submit(conn, card_id, actor, inputs):
    # Fetch the card/session, then re-read the card after taking the session lock:
    # a concurrent successful sweep may have invalidated this very card while we
    # were waiting on the lock, and the stale snapshot must not be transitioned.
    card = blind_store.get(conn, card_id)
    session = registry.session(conn, card["session_id"], lock=True)
    card = blind_store.get(conn, card_id)
    if card["witness_id"] != actor:
        raise DomainError(403, "Only the assigned witness may handle this blind card")
    readings = blind_store.points(conn, card_id)

    if card["state"] == "invalid":
        return _archive_late(conn, card, session, readings, inputs, actor)
    if card["state"] != "issued":
        # Repeated submission against a decided card replays the archived verdict.
        return _serialize(card, readings, actor)

    registry.working(session)
    if card["revision"] != session["revision"]:
        # Defensive guard: the sweep that advanced the revision invalidates the card
        # in the same transaction, so reaching here means the lifecycle invariant
        # was bypassed. Refuse to grade a card against a stale staircase.
        raise DomainError(409, "The staircase changed after this card was issued; the card is invalid")

    entered = _validate_inputs(card, session, readings, inputs)
    verdict = True
    for point in readings:
        measured = entered[point["rpm"]]
        error = max(abs(measured.observed_up - point["expected_up"]),
                    abs(measured.observed_down - point["expected_down"]))
        actual_gap = abs(measured.observed_up - measured.observed_down)
        verdict &= error <= 2 and actual_gap <= session["allowed_hysteresis_deg"]
        conn.execute("UPDATE witness_points SET observed_up=%s,observed_down=%s WHERE card_id=%s AND rpm=%s",
                     (measured.observed_up, measured.observed_down, card_id, point["rpm"]))
    conn.execute("UPDATE blind_cards SET state=%s,decided_at=now() WHERE id=%s",
                 ("passed" if verdict else "failed", card_id))
    if verdict:
        conn.execute("UPDATE dial_sessions SET state='released' WHERE id=%s", (card["session_id"],))
    return view(conn, card_id, actor)
