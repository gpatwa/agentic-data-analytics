"""Command line for the DuckDB end-to-end runs (`reference_stack/e2e_duckdb.py`). Local only: nothing leaves this computer, no warehouse is contacted.

    python -m reference_stack.e2e_run retail --data DIR prompts OUT.json
    python -m reference_stack.e2e_run retail --data DIR score REPLIES.json [--report FILE] [--model-note TEXT]
    python -m reference_stack.e2e_run olist  --data CSV_DIR --work DIR prompts OUT.json
    python -m reference_stack.e2e_run olist  --data CSV_DIR --work DIR score REPLIES.json [--report FILE]
    python -m reference_stack.e2e_run retail --data DIR matrix REPLIES.json SYNONYMS.json --report FILE
    python -m reference_stack.e2e_run retail --data DIR record OUT.json     (a live model from the environment; sends prompts, never data)

`DIR` holds `online_retail_ii.parquet` (from `reference_stack.loaders.online_retail.convert`); `CSV_DIR` holds the Olist CSVs. A replies file maps a case id to
a model-shaped reply: a typed intent, or {"unsupported_request": true}."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import duckdb

from reference_stack import e2e_duckdb as e


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="reference_stack.e2e_run", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dataset", choices=("retail", "retail2", "retail3", "retail_certified", "olist", "synthetic", "synthetic_certified", "synthetic_clean_certified"))
    p.add_argument("--data", required=True, type=Path)
    p.add_argument("--work", type=Path, help="olist: a directory for the prepared Parquet files")
    p.add_argument("--paraphrases", type=Path, help="a JSON file {case id: [paraphrase, ...]} for this dataset; each becomes a case with the original's expectation and key")
    p.add_argument("--paraphrases-only", action="store_true", help="with --paraphrases: keep only the paraphrase cases (the originals were recorded already)")
    sub = p.add_subparsers(dest="action", required=True)
    pr = sub.add_parser("prompts")
    pr.add_argument("out", type=Path)
    sc = sub.add_parser("score")
    sc.add_argument("replies", type=Path)
    sc.add_argument("--report", type=Path)
    sc.add_argument("--model-note", default="a Claude agent standing in for the model, given the exact prompt the product builds and nothing else")
    rec = sub.add_parser("record", help="ask a live model (from the environment's settings) every question's product prompt and save its replies")
    rec.add_argument("out", type=Path, help="the replies file; with --repeats N, OUT-1.json ... OUT-N.json")
    rec.add_argument("--price-in", type=float, help="USD per million input tokens, supplied by you from the provider's price list (cost is reported only when both prices are given)")
    rec.add_argument("--price-out", type=float, help="USD per million output tokens")
    rec.add_argument("--repeats", type=int, default=1, help="ask every question N times (the spread across repeats is itself a measure)")
    mx = sub.add_parser("matrix", help="the five setups side by side, from recorded model replies and recorded blind synonyms")
    mx.add_argument("replies", type=Path)
    mx.add_argument("synonyms", type=Path)
    mx.add_argument("--report", type=Path, required=True)
    mx.add_argument("--model-note", default="a Claude agent standing in for the model, given the exact prompt the product builds and nothing else")
    args = p.parse_args(argv)
    try:
        if args.dataset == "retail_certified":
            from reference_stack import e2e_online_retail as m

            dataset = m.build_certified(args.data)
        elif args.dataset in ("retail", "retail2", "retail3"):
            from reference_stack import e2e_online_retail as m

            dataset = m.build(args.data, {"retail2": 2, "retail3": 3}.get(args.dataset, 1))
        elif args.dataset in ("synthetic", "synthetic_certified", "synthetic_clean_certified"):
            from reference_stack import e2e_synthetic as m

            if not args.work:
                print("refused: synthetic needs --work", file=sys.stderr)
                return 2
            dataset = {"synthetic_certified": m.build_certified, "synthetic_clean_certified": m.build_clean_certified}.get(args.dataset, m.build)(args.data, args.work)
        else:
            from reference_stack import e2e_olist as m

            if not args.work:
                print("refused: olist needs --work", file=sys.stderr)
                return 2
            dataset = m.build(args.data, args.work)
        if args.paraphrases:
            dataset = e.with_paraphrases(dataset, e.load_json(args.paraphrases), only=args.paraphrases_only)
        if args.action == "prompts":
            args.out.write_text(json.dumps(e.capture_prompts(dataset), indent=1))
            print(f"wrote {len(dataset.cases)} prompts")
            return 0
        if args.action == "record":
            from reference_stack import live_model

            if not 1 <= args.repeats <= 10:
                print("refused: --repeats must be 1 to 10", file=sys.stderr)
                return 2
            client = live_model.build_client()
            prompts = e.capture_prompts(dataset)
            for i in range(1, args.repeats + 1):
                replies = live_model.record_replies(client, prompts)
                target = args.out if args.repeats == 1 else args.out.with_name(f"{args.out.stem}-{i}{args.out.suffix}")
                target.write_text(json.dumps(replies, indent=1))
                usage = getattr(client, "usage", None)
                if usage is not None:
                    target.with_name(target.stem + "-usage.json").write_text(json.dumps(live_model.summarize_usage(usage, price_in_per_mtok=args.price_in, price_out_per_mtok=args.price_out), indent=1))
                    usage.clear()
            print(f"recorded {args.repeats} x {len(prompts)} replies from {live_model.describe()}")
            return 0
        if args.action == "matrix":
            proposed = {k: v for k, v in e.load_json(args.synonyms).items() if k != "notes"}
            matrix = e.run_matrix(dataset, e.load_json(args.replies), proposed)
            args.report.write_text(e.render_matrix(dataset, matrix, model_note=args.model_note, internal_only=args.dataset == "olist"))
            print(f"wrote {args.report}")
            return 0
        results = e.score(dataset, e.load_json(args.replies))
        text = e.render_report(dataset, results, model_note=args.model_note)
        (args.report.write_text(text) if args.report else sys.stdout.write(text))
        bad = sum(r["status"] in ("wrong_answer", "wrongly_answered", "error") for r in results)
        return 1 if bad else 0
    except (OSError, ValueError, KeyError, duckdb.Error, RuntimeError) as exc:
        from reference_stack.live_model import LiveModelNotConfigured

        print(f"refused: {exc if isinstance(exc, LiveModelNotConfigured) else type(exc).__name__}", file=sys.stderr)  # a fixed message that names settings, never a value
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
