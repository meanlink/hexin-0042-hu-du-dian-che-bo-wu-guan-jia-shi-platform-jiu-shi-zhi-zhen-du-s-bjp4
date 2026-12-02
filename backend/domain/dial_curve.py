import numpy as np
from bisect import bisect_right
from sklearn.isotonic import IsotonicRegression

from core.errors import DomainError


def fit(raw):
    rpm = np.array([p["rpm"] for p in raw])
    angles = np.array([p["angle_deg"] for p in raw])
    weights = np.array([3 if p["source"] == "index_pin" else 1 for p in raw])
    fitted = IsotonicRegression(increasing=True).fit_transform(rpm, angles, sample_weight=weights)
    rmse = float(np.sqrt(np.average((fitted - angles)**2, weights=weights)))
    knots = [(int(x), float(y), float(z)) for x, y, z in zip(rpm, angles, fitted, strict=True)]
    return knots, rmse


def assemble(sets, limit):
    curves = {}
    audits = []
    for direction, raw in sets.items():
        curves[direction], rmse = fit(raw)
        audits.append(rmse)
    peak = max(abs(up[2] - down[2]) for up, down in zip(curves["up"], curves["down"], strict=True))
    rmse = max(audits)
    issue = None
    if peak > limit:
        issue = "Directional hysteresis exceeds this dial's display tolerance"
    elif rmse > 2.5:
        issue = "Weighted angular correction exceeds 2.5 degrees RMS"
    return curves, peak, rmse, issue


def blind_points(up, down):
    intervals = [(a, b) for a, b in zip(up, up[1:]) if b["rpm"] - a["rpm"] >= 2]
    pick = [intervals[len(intervals)//3], intervals[2*len(intervals)//3]]
    by_speed = {row["rpm"]: row["fitted_deg"] for row in down}
    observations = []
    for lower, upper in pick:
        a, b = lower["rpm"], upper["rpm"]
        rpm = (a + b) // 2
        frac = (rpm - a) / (b - a)
        rising = lower["fitted_deg"] + frac * (upper["fitted_deg"] - lower["fitted_deg"])
        falling = by_speed[a] + frac * (by_speed[b] - by_speed[a])
        observations.append((rpm, rising, falling))
    return observations


def interpolate_deg(curve, rpm):
    """Linear interpolation of a fitted (rpm -> fitted_deg) knot curve at rpm."""
    rpms = [row["rpm"] for row in curve]
    if rpm <= rpms[0]:
        return float(curve[0]["fitted_deg"])
    if rpm >= rpms[-1]:
        return float(curve[-1]["fitted_deg"])
    i = bisect_right(rpms, rpm) - 1
    lower, upper = curve[i], curve[i + 1]
    frac = (rpm - lower["rpm"]) / (upper["rpm"] - lower["rpm"])
    return float(lower["fitted_deg"] + frac * (upper["fitted_deg"] - lower["fitted_deg"]))


def select_blind_points(top_rpm, used_rpms, up, down):
    """Pick the two blind speeds for a calibration.

    The admissible set is every integer speed inside the dial range that has never
    appeared in any historical sweep batch or on any previously issued card. The two
    points are placed around the lower/upper thirds of that free set so the witness
    spans the scale; if fewer than two speeds remain, signing is stopped with a
    domain conflict and no card is created.
    """
    candidates = [rpm for rpm in range(1, int(top_rpm) + 1) if rpm not in used_rpms]
    if len(candidates) < 2:
        raise DomainError(
            409,
            f"Only {len(candidates)} unused integer speed(s) remain in the 1-{top_rpm} rpm "
            "range; two blind points are required, so card signing is stopped",
        )
    first = candidates[len(candidates) // 3]
    second = candidates[2 * len(candidates) // 3]
    if second == first:  # pragma: no cover - formula keeps the indices distinct for n >= 2
        second = candidates[-1]
    return [
        (rpm, interpolate_deg(up, rpm), interpolate_deg(down, rpm))
        for rpm in (first, second)
    ]
