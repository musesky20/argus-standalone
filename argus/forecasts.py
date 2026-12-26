"""Structured forecasting: base rates, small Bayesian updates, Brier scoring.

Method (Tetlock / Good Judgment Project): resolvable questions, start from a
base rate, update in small steps as evidence arrives, and keep score.
Probabilities are fractions in (0, 1), capped away from 0 and 1.
"""
import json
from datetime import date, timedelta

from .db import now_iso

CAP_LOW, CAP_HIGH = 0.02, 0.98


def clamp(p):
    return max(CAP_LOW, min(CAP_HIGH, float(p)))


def brier_score(probability, outcome):
    """Lower is better. 0 = perfect, 0.25 = always saying 50%."""
    return (float(probability) - int(outcome)) ** 2


def bayesian_update(prior, likelihood_ratio):
    """Update a probability with evidence.

    likelihood_ratio = P(evidence | event happens) / P(evidence | it doesn't).
    LR > 1 supports the event, LR < 1 argues against it. Keep LRs modest
    (roughly 0.5-2) for single headlines: small, frequent updates beat lurches.
    """
    prior = clamp(prior)
    odds = prior / (1 - prior)
    new_odds = odds * float(likelihood_ratio)
    return clamp(new_odds / (1 + new_odds))


def add_forecast(conn, question, probability, base_rate=None, base_rate_note="",
                 drivers_for=None, drivers_against=None, what_would_change="",
                 resolve_by="", resolution_criteria=""):
    cur = conn.execute(
        """INSERT OR IGNORE INTO forecasts(question, probability, base_rate,
           base_rate_note, drivers_for, drivers_against, what_would_change,
           resolve_by, resolution_criteria, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (question, clamp(probability), base_rate, base_rate_note,
         json.dumps(drivers_for or []), json.dumps(drivers_against or []),
         what_would_change, resolve_by, resolution_criteria, now_iso()),
    )
    conn.commit()
    return cur.lastrowid


def update_forecast(conn, forecast_id, likelihood_ratio, evidence):
    row = conn.execute("SELECT * FROM forecasts WHERE id=?", (forecast_id,)).fetchone()
    if row is None or row["status"] != "open":
        raise ValueError("forecast not open")
    old = row["probability"]
    new = bayesian_update(old, likelihood_ratio)
    conn.execute("UPDATE forecasts SET probability=? WHERE id=?", (new, forecast_id))
    conn.execute(
        "INSERT INTO forecast_updates(forecast_id, updated_at, old_probability, new_probability, evidence)"
        " VALUES (?,?,?,?,?)",
        (forecast_id, now_iso(), old, new, evidence),
    )
    conn.commit()
    return old, new


def resolve_forecast(conn, forecast_id, outcome):
    row = conn.execute("SELECT * FROM forecasts WHERE id=?", (forecast_id,)).fetchone()
    if row is None:
        raise ValueError("no such forecast")
    score = brier_score(row["probability"], outcome)
    conn.execute(
        "UPDATE forecasts SET status='resolved', outcome=?, brier=? WHERE id=?",
        (int(outcome), score, forecast_id),
    )
    conn.commit()
    return score


def calibration(conn):
    rows = conn.execute(
        "SELECT probability, outcome, brier FROM forecasts WHERE status='resolved'"
    ).fetchall()
    open_count = conn.execute(
        "SELECT COUNT(*) c FROM forecasts WHERE status='open'").fetchone()["c"]
    if not rows:
        return {"open": open_count, "resolved": 0, "avg_brier": None,
                "note": "No forecast has resolved yet. When one does, Argus scores it "
                        "with a Brier score (lower is better; 0 is perfect) and tracks "
                        "whether its 70% calls happen about 70% of the time."}
    return {"open": open_count, "resolved": len(rows),
            "avg_brier": sum(r["brier"] for r in rows) / len(rows),
            "note": "Average Brier score across resolved forecasts."}


def seed_example_forecasts(conn):
    """Generic example forecasts with relative dates. Edit or delete freely."""
    in_30 = (date.today() + timedelta(days=30)).isoformat()
    in_90 = (date.today() + timedelta(days=90)).isoformat()
    examples = [
        dict(question="Will the central bank cut its policy rate within 90 days?",
             probability=0.30, base_rate=0.25,
             base_rate_note="Example base rate: replace with how often similar "
                            "central banks cut in similar conditions.",
             drivers_for=["Borrowing costs are high, pressuring growth."],
             drivers_against=["Inflation may still be above target."],
             what_would_change="A soft inflation print or a dovish official statement.",
             resolve_by=in_90,
             resolution_criteria="Resolves YES if an official rate cut is announced by the date."),
        dict(question="Will oil close above its recent range within 30 days?",
             probability=0.35, base_rate=0.30,
             base_rate_note="Example base rate from similar supply-risk periods.",
             drivers_for=["Shipping risk can lift prices quickly."],
             drivers_against=["Demand may soften and cap prices."],
             what_would_change="A confirmed supply disruption or a sharp demand drop.",
             resolve_by=in_30,
             resolution_criteria="Resolves YES on a reported daily close above the stated level."),
        dict(question="Will the main stock index end next month higher?",
             probability=0.54, base_rate=0.56,
             base_rate_note="Historically, broad indices rise in a bit more than half of months.",
             drivers_for=["Earnings and liquidity may support prices."],
             drivers_against=["High rates can pull money away from shares."],
             what_would_change="A rate surprise or a sharp currency move.",
             resolve_by=in_30,
             resolution_criteria="Compare official month-end closes."),
    ]
    return [add_forecast(conn, **e) for e in examples]
