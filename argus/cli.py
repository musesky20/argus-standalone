"""Command line: init / fetch / serve / forecasts / prices / backup."""
import argparse
import json
import os
import sys

from . import engine, forecasts as fc
from .db import connect, export_all, seed_from_config
from .server import serve


def load_config(path="config.json"):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    example = "config.example.json"
    if os.path.exists(example):
        with open(example, encoding="utf-8") as fh:
            return json.load(fh)
    return {"database": "argus.db", "feeds": [], "watchlist": [], "themes": []}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="argus", description="Argus standalone")
    parser.add_argument("--config", default="config.json")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="Create the database, seed watchlist/themes/example forecasts")
    fetch = sub.add_parser("fetch", help="Run one news cycle")
    fetch.add_argument("--demo", action="store_true",
                       help="Offline demo stories instead of live RSS")
    serve_cmd = sub.add_parser("serve", help="Serve the local dashboard")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8765)
    sub.add_parser("forecasts", help="List open forecasts and calibration")
    resolve = sub.add_parser("resolve", help="Resolve a forecast: resolve ID yes|no")
    resolve.add_argument("id", type=int)
    resolve.add_argument("outcome", choices=["yes", "no"])
    update = sub.add_parser("update-forecast",
                            help="Bayesian update: update-forecast ID LIKELIHOOD_RATIO 'evidence'")
    update.add_argument("id", type=int)
    update.add_argument("likelihood_ratio", type=float)
    update.add_argument("evidence")
    price = sub.add_parser("add-price",
                           help="Add a sourced price: add-price PRODUCT COUNTRY PRICE CURRENCY SOURCE DATE")
    for arg in ["product", "country", "price", "currency", "source", "date"]:
        price.add_argument(arg)
    backup = sub.add_parser("backup", help="Export everything to a JSON file")
    backup.add_argument("path", nargs="?", default="argus-backup.json")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    db_path = config.get("database", "argus.db")
    conn = connect(db_path)

    if args.command == "init":
        seed_from_config(conn, config)
        fc.seed_example_forecasts(conn)
        print(f"Initialised {db_path} with watchlist, themes and example forecasts.")
    elif args.command == "fetch":
        result = engine.run_cycle(
            conn, config,
            demo_stories=engine.DEMO_STORIES if args.demo else None)
        print(json.dumps(result, indent=2))
        if result["errors"]:
            print("Feed errors (cycle continued):", *result["errors"], sep="\n  ",
                  file=sys.stderr)
    elif args.command == "serve":
        conn.close()
        serve(db_path, args.host, args.port)
        return 0
    elif args.command == "forecasts":
        for row in conn.execute("SELECT * FROM forecasts WHERE status='open' ORDER BY id"):
            print(f"#{row['id']} {round(row['probability']*100)}%  {row['question']}"
                  f"  (by {row['resolve_by']})")
        print(json.dumps(fc.calibration(conn), indent=2))
    elif args.command == "resolve":
        score = fc.resolve_forecast(conn, args.id, 1 if args.outcome == "yes" else 0)
        print(f"Resolved. Brier score: {score:.3f} (lower is better)")
    elif args.command == "update-forecast":
        old, new = fc.update_forecast(conn, args.id, args.likelihood_ratio, args.evidence)
        print(f"Forecast #{args.id}: {old:.0%} -> {new:.0%}")
    elif args.command == "add-price":
        conn.execute(
            "INSERT INTO price_observations(product, country, price, currency, source, observed_on)"
            " VALUES (?,?,?,?,?,?)",
            (args.product, args.country, float(args.price), args.currency,
             args.source, args.date))
        conn.commit()
        print("Price observation saved (sourced).")
    elif args.command == "backup":
        with open(args.path, "w", encoding="utf-8") as fh:
            json.dump(export_all(conn), fh, indent=2)
        print(f"Backup written to {args.path}")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
