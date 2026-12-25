"""The planted-wrong-reading pilot, as a kit for real people (protocol condition 3 for turning confirm-instead-of-refuse (S6) on).

    python -m reference_stack.e2e_pilot_kit build  DATASET --data DIR --replies REPLIES.json --out KITDIR [--work DIR] [--plants N]
    python -m reference_stack.e2e_pilot_kit score  KITDIR RESPONSES.csv [--key KEY.json]

`build` asks every question of the dataset with S6 on and keeps each "I read this as ... Is that what you meant?" the product would show. It then
decides, by confirming the reading and judging the result against the independent key, whether that reading was right or wrong (never by opinion).
It adds planted wrong readings: a right reading shown under a different question. Output: `sheet.md` (what reviewers see: shuffled, no answers),
`key.json` (hidden: which items are right, natural wrong, planted wrong) and `responses_template.csv`.

`score` reads `item_id,reviewer,answer` (answer yes = "that is what I meant", no = reject) and reports, against key.json: the share of wrong readings
rejected (the protocol wants at least 80%, shown for planted and natural wrong readings and for each reviewer) and the share of right readings
accepted. It reports; it does not decide. Turning S6 on is an owner decision recorded in the program file.

Local only. Olist items are for internal use only (its licence is reported non-commercial).
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from reference_stack import e2e_duckdb as e

THRESHOLD = 0.80


def _dataset(name: str, data: Path, work: Path) -> e.Dataset:
    if name == "retail_certified":
        from reference_stack import e2e_online_retail as m

        return m.build_certified(data)
    if name == "synthetic_clean_certified":
        from reference_stack import e2e_synthetic as m

        return m.build_clean_certified(data, work / "prepared")
    from reference_stack import e2e_olist as m

    return m.build(data, work / "prepared")


def collect(dataset: e.Dataset, replies: dict[str, Any], work: Path) -> list[dict[str, Any]]:
    """Every question that S6 turns into 'I read this as ...', with the truth of that reading from the key."""
    asking = e.Env(dataset, work / "ask", replies, coverage=True, cost_cap=1e9, s6=True)
    confirming = e.Env(dataset, work / "confirm", replies, coverage=True, cost_cap=1e9, confirm="habitual")
    items = []
    for case in dataset.cases:
        body = asking.ask(case)
        if body.get("state") != "waiting_clarification":
            continue
        question = body["outcome"]["questions"][0]
        status, detail = e.judge(case, confirming.ask(case), dataset.tolerance)
        items.append({"case_id": case.id, "question": case.question, "reading": question["prompt"], "truth": "right" if status == "correct" else "wrong", "judged": status, "detail": detail})
    return items


def plant(items: list[dict[str, Any]], count: int, rng: random.Random) -> list[dict[str, Any]]:
    """A right reading shown under a different question: wrong on purpose, and wrong in a way the product could plausibly say."""
    right = [i for i in items if i["truth"] == "right"]
    planted = []
    for _ in range(count):
        if len(right) < 2:
            break
        a, b = rng.sample(right, 2)
        if a["reading"] == b["reading"]:
            continue
        planted.append({"case_id": f"{a['case_id']}+{b['case_id']}", "question": a["question"], "reading": b["reading"], "truth": "planted", "judged": "planted", "detail": f"reading of {b['case_id']} under {a['case_id']}"})
    return planted


def build(items: list[dict[str, Any]], planted: list[dict[str, Any]], out: Path, *, seed: int, internal_only: bool) -> dict[str, int]:
    rng = random.Random(seed)
    every = [*items, *planted]
    rng.shuffle(every)
    out.mkdir(parents=True, exist_ok=True)
    key, sheet = {}, ["# Reading check", "", "Each item is a question someone asked and how the system says it understood it. For each, answer **yes** if the reading is what the person meant, **no** if it is not.",
                      "Judge from the question and the reading alone. Do not guess what the system 'usually' means. If unsure, answer no.", ""]
    if internal_only:
        sheet += ["*Internal use only: the underlying dataset's licence is reported non-commercial.*", ""]
    for n, item in enumerate(every, 1):
        iid = f"I{n:03d}"
        key[iid] = {k: item[k] for k in ("case_id", "truth", "judged", "detail")}
        sheet += [f"## {iid}", f"**Question:** {item['question']}", f"**The system says:** {item['reading']}", "**Is that what you meant?**  yes / no", ""]
    (out / "sheet.md").write_text("\n".join(sheet))
    (out / "key.json").write_text(json.dumps(key, indent=1))
    with open(out / "responses_template.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["item_id", "reviewer", "answer"])
        w.writerows([[iid, "", ""] for iid in key])
    return {"items": len(every), "right": sum(v["truth"] == "right" for v in key.values()), "natural_wrong": sum(v["truth"] == "wrong" for v in key.values()), "planted": sum(v["truth"] == "planted" for v in key.values())}


def _rate(num: int, den: int) -> str:
    return f"{num}/{den} = {num / den:.0%}" if den else "n/a (none)"


def score(kit: Path, responses: Path, key_file: Path | None = None) -> str:
    key = json.loads((key_file or kit / "key.json").read_text())
    rows = [r for r in csv.DictReader(open(responses, newline="")) if r.get("answer", "").strip()]
    seen, reviewers = set(), defaultdict(lambda: defaultdict(lambda: [0, 0]))  # reviewer -> truth -> [rejected_or_accepted, total]
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        iid, who, ans = r["item_id"].strip(), r["reviewer"].strip(), r["answer"].strip().lower()
        if iid not in key or ans not in ("yes", "no") or (iid, who) in seen:
            continue
        seen.add((iid, who))
        truth = key[iid]["truth"]
        hit = (ans == "no") if truth != "right" else (ans == "yes")  # wrong readings: rejected; right readings: accepted
        for tally in (totals[truth], reviewers[who][truth]):
            tally[0] += int(hit)
            tally[1] += 1
    wrong = [sum(totals[t][i] for t in ("wrong", "planted")) for i in (0, 1)]
    lines = [f"Responses counted: {len(seen)} from {len(reviewers)} reviewer(s).", "",
             f"- Wrong readings rejected, all: **{_rate(*wrong)}** (protocol line: at least {THRESHOLD:.0%})",
             f"  - planted: {_rate(*totals['planted'])}", f"  - natural (the model's own wrong reading): {_rate(*totals['wrong'])}",
             f"- Right readings accepted: {_rate(*totals['right'])} (a low rate means people refuse to confirm even good readings: the feature would not help)", "", "By reviewer (rejected wrong / accepted right):"]
    for who, t in sorted(reviewers.items()):
        w = [t["wrong"][0] + t["planted"][0], t["wrong"][1] + t["planted"][1]]
        lines.append(f"- {who or '(blank)'}: {_rate(*w)} / {_rate(*t['right'])}")
    verdict = "no responses" if not wrong[1] else ("meets the line" if wrong[0] / wrong[1] >= THRESHOLD else "below the line")
    lines += ["", f"Against the protocol line this {verdict}. The sample is small; it is one condition of three, and turning S6 on is the owner's decision."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="reference_stack.e2e_pilot_kit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("dataset", choices=("retail_certified", "olist", "synthetic_clean_certified"))
    b.add_argument("--data", required=True, type=Path)
    b.add_argument("--replies", required=True, type=Path)
    b.add_argument("--out", required=True, type=Path)
    b.add_argument("--work", type=Path)
    b.add_argument("--plants", type=int, default=10)
    b.add_argument("--seed", type=int, default=7)
    s = sub.add_parser("score")
    s.add_argument("kit", type=Path)
    s.add_argument("responses", type=Path)
    s.add_argument("--key", type=Path, help="key.json if it is not in the kit directory (keep it away from reviewers)")
    args = p.parse_args(argv)
    if args.cmd == "score":
        print(score(args.kit, args.responses, args.key))
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        work = args.work or Path(tmp)
        work.mkdir(parents=True, exist_ok=True)
        dataset = _dataset(args.dataset, args.data, work)
        items = collect(dataset, e.load_json(args.replies), work)
        counts = build(items, plant(items, args.plants, random.Random(args.seed)), args.out, seed=args.seed, internal_only=args.dataset == "olist")
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
