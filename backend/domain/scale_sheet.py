from core.errors import DomainError

from domain import analysis_store, blind_store, registry


def final(conn, session_id):
    session = registry.session(conn, session_id)
    if session["state"] != "released":
        raise DomainError(409, "The dial needs a successful blind card before exposing its gallery scale sheet")
    fit = analysis_store.for_revision(conn, session_id, session["revision"])
    if fit is None or fit["state"] != "usable":
        raise DomainError(409, "The scale sheet is only issued from the usable fit at the current revision")
    # The issuance interface recognizes only a card that passed under THIS fit.
    # Re-issues share one analysis, so select the decided passed card rather than
    # an arbitrary row of the (now many) cards attached to the analysis.
    card = blind_store.passed_for_analysis(conn, fit["id"])
    if card is None:
        raise DomainError(409, "No blind card has passed under the current fit")
    curves = analysis_store.knots(conn, fit["id"])
    steps = [{"rpm": up["rpm"], "up_deg": up["fitted_deg"], "down_deg": down["fitted_deg"],
              "hysteresis_deg": round(abs(up["fitted_deg"] - down["fitted_deg"]), 5)}
             for up, down in zip(curves["up"], curves["down"], strict=True)]
    return {"accession": session["accession"], "label": session["label"], "revision": session["revision"],
            "blind_card_id": card["id"], "peak_hysteresis_deg": fit["peak_hysteresis_deg"], "display_steps": steps}
