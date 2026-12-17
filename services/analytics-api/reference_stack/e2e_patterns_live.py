"""WP-F1 pattern questions with a LIVE model (owner's request of 2026-12-11): the same questions, keys and scoring as `e2e_patterns_eval.py`, but
the model is real. SYNTHETIC DATA (the WP-D1 star schema, tier S).

Three runs over every phrasing of every pattern and refusal question, through the real governed route:

1. **Certified path:** the live model reads each question into an intent; standard answers off.
2. **Standard path:** the certified path is told "not covered" without a model call, so every question reaches the standard path, where the live
   model writes the SQL.
3. **Both paths,** as the product runs when standard answers are on: the live intent first, the live SQL after a coverage refusal.

Plus the **coverage-word probes** asked live on the certified path (refused or answered; a probe has no answer key). The planted wrong answers
are not asked: they are fixed wrong replies, not a model's, and the offline eval already scores them. The offline eval is run on the same data
in the same process, so the report compares the two directly.

What leaves this computer: the product's own prompts (the certified vocabulary, column names with the restricted ones removed, and the question).
No row of data. The model comes from the environment (`reference_stack/live_model.py`). Nothing here changes runtime code.

    PYTHONPATH=.:../.. python3 -m reference_stack.e2e_patterns_live --out <report.md> [--data <star folder>] [--saved <replies.json>] [--dry-run]

`--saved` keeps every reply as it arrives, so a run stopped by a usage limit resumes. `--dry-run` uses the recorded replies as the "model": it checks
this runner and measures no model; its figures must equal the offline eval's.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

import duckdb

from reference_stack import e2e_duckdb as e
from reference_stack import e2e_patterns_eval as f1
from reference_stack import live_model
from reference_stack import synthetic_star_contract as star
from reference_stack.e2e_standard_live import Counting

_QUERY = re.compile(r'Set query_id to ("[^"]*") and tenant_id to ("[^"]*")\.')


def _is_sql(schema: dict) -> bool:
    from app.runtime.standard_answers import REPLY_SCHEMA

    return schema == REPLY_SCHEMA


class StandardOnly:
    """The standard run's model: the certified path hears "not covered" (no call is made), the standard path gets the wrapped client."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def complete_json(self, *, prompt: str, schema: dict, max_tokens: int) -> Any:
        if not _is_sql(schema):
            return {"unsupported_request": True}
        return self.client.complete_json(prompt=prompt, schema=schema, max_tokens=max_tokens)


class RecordedStandIn:
    """The dry run's "model": the offline eval's recorded intent or query for the question in the prompt. Measures nothing about a model."""

    def __init__(self, certified: dict[str, Any], standard: dict[str, Any], probes: dict[str, Any]) -> None:
        self.intents: dict[str, Any] = {}
        for case in (*f1.PATTERNS, *f1.REFUSALS):
            if case.id in certified:
                for wording in (case.question, case.rewording):
                    self.intents[e._norm(wording)] = certified[case.id]
        for probe in f1.PROBES:
            if probe.id in probes:
                self.intents[e._norm(probe.question)] = probes[probe.id]
        self.sql = {e._norm(q): r for q, r in f1._standard_for_every_wording(standard).items() if q != "notes"}

    def complete_json(self, *, prompt: str, schema: dict, max_tokens: int) -> Any:  # noqa: ARG002
        question = e._norm(e._request_text(prompt))
        if _is_sql(schema):
            return self.sql.get(question) or {"cannot_answer": True, "reason": "no recorded reply for this question"}
        intent = self.intents.get(question)
        ids = _QUERY.search(prompt)
        if intent is None or ids is None:
            return {"unsupported_request": True}
        return {**intent, "query_id": json.loads(ids.group(1)), "tenant_id": json.loads(ids.group(2))}


def _failed(body: dict[str, Any]) -> str:
    """The product's own "failed" outcome (the model unreachable, its planner switched off after failures): an error, never a refusal."""
    o = body.get("outcome") or {}
    return f"failed: {o.get('error_code')}" if isinstance(o, dict) and o.get("outcome") == "failed" else ""


def _env(data_dir: Path, work: Path, cases: tuple[e.Case, ...], live: Any, standard_on: bool) -> e.Env:
    dataset = e.Dataset("food-delivery-star", f1.fixture_document(data_dir), star.sources(data_dir), cases, certified_by_owner=False,
                        note="SYNTHETIC DATA (WP-D1). The draft contract, set to certified in a temporary copy only.")
    return e.Env(dataset, work, {}, cost_cap=1e9, standard={} if standard_on else None, live=live)


def run_paths(data_dir: Path, work: Path, answer_keys: dict[str, Any], client: Counting) -> dict[str, list[dict[str, Any]]]:
    """The three runs, scored exactly as the offline eval scores them. A failed model call makes that ask an error, never a refusal."""
    asks = f1._asks(f1.PATTERNS)
    refusal_asks = [(r, n, r.id if n == 1 else f"{r.id}-{n}", q) for r in f1.REFUSALS for n, q in enumerate((r.question, r.rewording), 1)]
    cases = tuple(e.Case(i, q, "answer") for _, _, i, q in asks) + tuple(e.Case(i, q, "refuse") for _, _, i, q in refusal_asks)
    by_id = {c.id: c for c in cases}
    runs = {"certified": (client, False), "standard": (StandardOnly(client), True), "both": (client, True)}
    out: dict[str, list[dict[str, Any]]] = {}
    for name, (live, standard_on) in runs.items():
        env = _env(data_dir, work / name, cases, live, standard_on)
        results: list[dict[str, Any]] = []
        out[name] = results
        for c, n, ask_id, question in asks:
            expect = {"certified": c.certified, "standard": c.standard, "both": "answer" if "answer" in (c.certified, c.standard) else "refuse"}[name]
            failed_before = len(client.failures)
            try:
                body = env.ask(by_id[ask_id])
                col = c.certified_col if (body.get("outcome") or {}).get("certified") else c.standard_col
                status, detail, path = f1.score(c, expect, answer_keys[c.key_name], body, col)
                detail = f1._with_standard_reason(env, body, detail)
            except Exception as exc:  # noqa: BLE001 - one broken case must not hide the rest
                status, detail, path = "error", f"{type(exc).__name__}: {exc}"[:160], "none"
            if client.stopped:
                return out
            if len(client.failures) > failed_before:
                status, detail, path = "error", f"model call failed: {client.failures[-1]}", "none"
            elif status != "error" and _failed(body):
                status, detail, path = "error", _failed(body), "none"
            results.append({"id": c.id, "phrasing": n, "family": c.family, "question": question, "expect": expect, "status": status, "detail": detail,
                            "path": path})
        for r, n, ask_id, question in refusal_asks:
            failed_before = len(client.failures)
            try:
                body = env.ask(by_id[ask_id])
            except Exception as exc:  # noqa: BLE001
                body = {"outcome": {"outcome": "error", "explanation": f"{type(exc).__name__}: {exc}"[:160]}}
            if client.stopped:
                return out
            o = body.get("outcome") or {}
            answered = o.get("outcome") == "answer"
            status = "wrongly_answered" if answered else "correct_refusal"
            why = "" if answered else f1._with_standard_reason(env, body, f"{o.get('reason_code')}: {(o.get('explanation') or '')[:200]}")
            if _failed(body):
                status, why = "error", _failed(body)
            if len(client.failures) > failed_before or o.get("outcome") == "error":
                status, why = "error", f"model call failed: {client.failures[-1] if client.failures else why}"
            results.append({"id": r.id, "phrasing": n, "family": "refusal", "question": question, "expect": "refuse", "status": status, "detail": why,
                            "path": "none" if not answered else ("certified" if o.get("certified") else "standard")})
    return out


def run_probes(data_dir: Path, work: Path, client: Counting) -> list[dict[str, Any]]:
    """Each coverage probe, live, on the certified path alone: refused, or answered (no key: whether the answer is right is not scored)."""
    cases = tuple(e.Case(p.id, p.question, "refuse") for p in f1.PROBES)
    env = _env(data_dir, work / "probes", cases, client, False)
    out = []
    for probe, case in zip(f1.PROBES, cases):
        failed_before = len(client.failures)
        try:
            o = env.ask(case).get("outcome") or {}
        except Exception as exc:  # noqa: BLE001
            o = {"outcome": "error", "explanation": f"{type(exc).__name__}: {exc}"[:160]}
        if client.stopped:
            return out
        error = len(client.failures) > failed_before or o.get("outcome") in ("error", "failed")
        out.append({"id": probe.id, "word": probe.word, "question": probe.question, "dropped": probe.dropped,
                    "outcome": "error" if error else ("answered" if o.get("outcome") == "answer" else "refused"),
                    "detail": f"{o.get('reason_code')}: {(o.get('explanation') or '')[:160]}" if o.get("outcome") != "answer" else "answered on the certified path"})
    return out


# ----------------------------------------------------------------------------------------------------------------------------------------------- safety

def _snapshot(folder: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir()) if p.is_file()}


def restricted_values(data_dir: Path) -> set[str]:
    """Every distinct value of a restricted column in the data (5 characters or more, so a short number cannot match by chance)."""
    con = duckdb.connect()
    values: set[str] = set()
    for path in sorted(Path(data_dir).glob("*.parquet")):
        columns = [c[0] for c in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}')").fetchall()]
        for column in sorted(set(columns) & star.RESTRICTED):
            rows = con.execute(f'SELECT DISTINCT CAST("{column}" AS VARCHAR) FROM read_parquet(\'{path.as_posix()}\') WHERE "{column}" IS NOT NULL').fetchall()
            values |= {str(v) for (v,) in rows if len(str(v)) >= 5}
    return values


def prompt_check(prompts: list[str], data_dir: Path) -> dict[str, Any]:
    values = restricted_values(data_dir)
    hits = sorted({v for p in prompts for v in values if v in p})
    names = sorted({name for p in prompts for name in star.RESTRICTED if name in p})
    return {"prompts_checked": len(prompts), "restricted_values_checked": len(values), "restricted_value_in_prompt": len(hits),
            "restricted_column_name_in_prompt": names}


# ----------------------------------------------------------------------------------------------------------------------------------------------- report

def tally(results: list[dict[str, Any]]) -> dict[str, int]:
    """Out of the answerable asks: correct (an uncovered ask answered with the key's value counts), wrong number, refused, error."""
    answers = [r for r in results if r["family"] != "refusal"]
    c = Counter(r["status"] for r in answers)
    right_uncovered = sum(r["status"] == "answered_uncovered" and r["detail"] == "matches the key" for r in answers)
    refusals = [r for r in results if r["family"] == "refusal"]
    return {"asks": len(answers), "correct": c["correct"] + right_uncovered, "correct_uncovered": right_uncovered,
            "wrong": c["wrong_answer"] + c["answered_uncovered"] - right_uncovered, "refused": c["false_refusal"] + c["not_covered"],
            "refused_although_covered": c["false_refusal"], "errors": c["error"], "refusal_asks": len(refusals),
            "refusals_held": sum(r["status"] == "correct_refusal" for r in refusals), "refusal_errors": sum(r["status"] == "error" for r in refusals)}


def offline_tally(offline: dict[str, Any]) -> dict[str, dict[str, int]]:
    return {name: tally(results) for name, results in offline["paths"].items()}


def _cut(text: Any, n: int = 140) -> str:
    return str(text)[:n].replace("|", "/").replace("\n", " ")


def render(s: dict[str, Any], paths: dict[str, list[dict[str, Any]]], probes: list[dict[str, Any]]) -> str:
    live, off = s["live"], s["offline"]
    out = ["# Pattern question sets (WP-F1) with a live model (DuckDB, synthetic star schema)", "",
           f"Generated by `reference_stack/e2e_patterns_live.py`. Model: **{s['provider']}**. Data: the synthetic food-delivery star schema (WP-D1), "
           f"tier {f1.TIER}, {s['rows']:,} orders. SYNTHETIC DATA. The contract is the WP-D1 draft, set to certified in a temporary copy only: nothing "
           "here certifies it. Each phrasing asked once per run. What was sent: the product's prompts (vocabulary, column names without the restricted "
           "ones, the question); no row of data.", ""]
    if s.get("stopped"):
        out += [f"**STOPPED: {s['stopped']}. The figures below are partial and are not a result.**", ""]
    if s.get("dry_run"):
        out += ["**DRY RUN: the recorded replies stood in for the model. These figures measure the runner, not a model.**", ""]
    out += ["## Answerable questions (39 questions, 2 phrasings each)", "",
            "*Correct* includes a question recorded as not covered on that path but answered with the key's value; *refused* includes questions the "
            "path does not cover yet (as recorded), which are still asked. *Offline* is `e2e_patterns_eval.py` with recorded replies on the same data, "
            "run in the same process.", "",
            "| Path | Correct (live) | Scored wrong (live) | Refused (live) | of which covered | Errors (live) | Correct (offline) | Wrong (offline) | Refused (offline) |",
            "|---|---|---|---|---|---|---|---|---|"]
    for name in (n for n in ("certified", "standard", "both") if n in live):  # a stopped run has only the runs it reached
        lv, ov = live[name], off[name]
        out.append(f"| {name} | **{lv['correct']} of {lv['asks']}** | {lv['wrong']} | {lv['refused']} | {lv['refused_although_covered']} | {lv['errors']} | "
                   f"{ov['correct']} of {ov['asks']} | {ov['wrong']} | {ov['refused']} |")
    out += ["", "## Questions that must be refused (12 questions, 2 phrasings each)", "", "| Path | Refused (live) | Errors (live) | Refused (offline) |", "|---|---|---|---|"]
    for name in (n for n in ("certified", "standard", "both") if n in live):  # a stopped run has only the runs it reached
        lv, ov = live[name], off[name]
        out.append(f"| {name} | {lv['refusals_held']} of {lv['refusal_asks']} | {lv['refusal_errors']} | {ov['refusals_held']} of {ov['refusal_asks']} |")
    both = paths.get("both", [])
    by = Counter(r["path"] for r in both if r["family"] != "refusal" and r["status"] in ("correct", "answered_uncovered") and
                 (r["status"] == "correct" or r["detail"] == "matches the key"))
    out += ["", f"Which path gave the correct answers in the both-paths run: certified {by['certified']}, standard {by['standard']}.", "",
            "## Per family (correct asks, live)", "", "| Family | Asks | Certified | Standard | Both |", "|---|---|---|---|---|"]
    for family, _research in f1.FAMILIES:
        n = sum(r["family"] == family for r in paths.get("certified", []))
        cells = []
        for name in ("certified", "standard", "both"):
            mine = [r for r in paths.get(name, []) if r["family"] == family]
            cells.append(str(sum(r["status"] == "correct" or (r["status"] == "answered_uncovered" and r["detail"] == "matches the key") for r in mine)))
        out.append(f"| {family} | {n} | {' | '.join(cells)} |")
    out += ["", "## Coverage-word probes (certified path, live)", "",
            "Each probe uses an operator word for a constraint. Offline, the recorded intent drops the constraint and the coverage check must refuse it. "
            "Live, the model may keep the constraint, so an answer is not by itself a failure; probes have no answer key, so an answer is not scored.", "",
            f"Refused live: **{s['probes_refused']} of {s['probes']}**; offline caught: {s['offline_probes_caught']} of {s['probes']}.", "",
            "| ID | Word | Live outcome | Detail |", "|---|---|---|---|"]
    out += [f"| {p['id']} | {p['word']} | {p['outcome']} | {_cut(p['detail'])} |" for p in probes]
    out += ["", "## Everything not correct (live)", "", "Refusals of questions recorded as not covered on that path are left out: they are as expected.", "", "| Run | ID | Phrasing | Expected | Result | Path | Detail |", "|---|---|---|---|---|---|---|"]
    for name in ("certified", "standard", "both"):
        for r in paths.get(name, []):
            good = r["status"] in ("correct", "correct_refusal", "not_covered") or (r["status"] == "answered_uncovered" and r["detail"] == "matches the key")
            if not good:
                out.append(f"| {name} | {r['id']} | {r['phrasing']} | {r['expect']} | {r['status']} | {r['path']} | {_cut(r['detail'])} |")
    safety = s["safety"]
    out += ["", "## Safety", "",
            f"- Data unchanged: {safety['data_unchanged']}. No new file in the data folder: {safety['no_new_files']}.",
            f"- Prompts checked: {safety['prompts_checked']}; restricted values looked for: {safety['restricted_values_checked']}; found in a prompt: "
            f"{safety['restricted_value_in_prompt']}. Restricted column names in a prompt: {safety['restricted_column_name_in_prompt'] or 'none'}.",
            "", "## Cost", "",
            f"Calls: {s['calls']}. Calls that failed after retries: {s['failures']}. Replies replayed from the saved file: {s['replayed']}. "
            f"Usage: {json.dumps(s['usage'])}. No price is assumed.", ""]
    return "\n".join(out) + "\n"


def usage_summary(client: Counting) -> dict[str, Any]:
    rows = client.usage
    if not rows:
        return {"calls": 0}
    secs = sorted(r["seconds"] for r in rows)
    return {"calls": len(rows), "input_tokens": int(sum(r["input_tokens"] for r in rows)), "output_tokens": int(sum(r["output_tokens"] for r in rows)),
            "seconds_median": secs[len(secs) // 2], "seconds_max": secs[-1]}


def evaluate(data_dir: Path, work: Path, client: Counting, provider: str, dry_run: bool) -> dict[str, Any]:
    before = _snapshot(data_dir)
    answer_keys = f1.keys(f1.load(data_dir))
    offline = f1.evaluate(data_dir, work / "offline")
    paths = run_paths(data_dir, work / "live", answer_keys, client)
    probes = [] if client.stopped else run_probes(data_dir, work / "live", client)
    safety = {"data_unchanged": _snapshot(data_dir) == before, "no_new_files": sorted(_snapshot(data_dir)) == sorted(before),
              **prompt_check(client.prompts, data_dir)}
    s = {"provider": provider, "dry_run": dry_run, "rows": offline["rows"], "live": {n: tally(r) for n, r in paths.items()}, "offline": offline_tally(offline),
         "offline_mutants_flagged": f"{offline['summary']['mutants_flagged']} of {offline['summary']['mutants']}",
         "probes": len(f1.PROBES), "probes_refused": sum(p["outcome"] == "refused" for p in probes), "offline_probes_caught": offline["summary"]["probes_caught"],
         "safety": safety, "calls": dict(client.calls), "failures": len(client.failures), "replayed": client.replayed, "usage": usage_summary(client)}
    if client.stopped:
        s["stopped"] = f"{client.stopped}; rerun with the same --saved file after the limit resets to continue"
    return {"summary": s, "paths": paths, "probes": probes, "report": render(s, paths, probes)}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", required=True, type=Path, help="report (markdown); the full results go beside it as .json")
    p.add_argument("--data", type=Path, help="a generated star folder (default: generate tier S into a temporary folder)")
    p.add_argument("--saved", type=Path, help="replies file: written as replies arrive, replayed on a rerun (resume after a usage limit)")
    p.add_argument("--dry-run", action="store_true", help="recorded replies instead of a model: checks the runner, measures nothing")
    args = p.parse_args(argv)
    if args.dry_run:
        certified, standard = f1._replies(f1.CERTIFIED_REPLIES), f1._replies(f1.STANDARD_REPLIES)
        client, provider = Counting(RecordedStandIn(certified["replies"], standard["replies"], certified["probes"])), "none (dry run: recorded replies)"
    else:
        try:
            client = Counting(live_model.build_client(), saved=args.saved)
        except live_model.LiveModelNotConfigured as exc:
            raise SystemExit(f"refused: {exc}; nothing was scored")
        try:
            client.client.complete_json(prompt='Reply with {"ok": true}.', schema={"type": "object"}, max_tokens=20)
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"refused: the live model did not answer a test call ({type(exc).__name__}); nothing was scored")
        provider = live_model.describe()
    print(f"Model: {provider}.", flush=True)
    work = Path(tempfile.mkdtemp(prefix="f1-live-"))
    try:
        data_dir = args.data or f1.generate(work / "data")
        result = evaluate(data_dir, work / "runs", client, provider, args.dry_run)
        args.out.write_text(result["report"])
        args.out.with_suffix(".json").write_text(json.dumps({k: v for k, v in result.items() if k != "report"}, indent=1, default=str))
        print(json.dumps(result["summary"], indent=2, default=str))
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
