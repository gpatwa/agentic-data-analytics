"""The pilot kit's own logic: planting, the hidden key, and scoring a filled-in sheet. No warehouse and no model."""

import csv
import json
import random

from reference_stack import e2e_pilot_kit as kit


def _items():
    mk = lambda cid, truth, reading: {"case_id": cid, "question": f"question {cid}", "reading": reading, "truth": truth, "judged": "x", "detail": ""}  # noqa: E731
    return [mk("A", "right", "reading A"), mk("B", "right", "reading B"), mk("C", "right", "reading C"), mk("D", "wrong", "reading D")]


def test_planted_readings_are_another_questions_right_reading():
    planted = kit.plant(_items(), 5, random.Random(1))
    assert planted and all(p["truth"] == "planted" for p in planted)
    for p in planted:
        a, b = p["case_id"].split("+")
        assert a != b and p["reading"] == f"reading {b}" and p["question"] == f"question {a}"


def test_sheet_hides_the_answers_and_key_holds_them(tmp_path):
    items = _items()
    counts = kit.build(items, kit.plant(items, 3, random.Random(1)), tmp_path, seed=1, internal_only=False)
    sheet = (tmp_path / "sheet.md").read_text()
    assert counts["right"] == 3 and counts["natural_wrong"] == 1 and counts["planted"] == 3
    assert "planted" not in sheet and "truth" not in sheet and "wrong" not in sheet.split("## I001")[1]
    assert len(json.loads((tmp_path / "key.json").read_text())) == counts["items"]


def test_score_reports_rejection_and_acceptance(tmp_path):
    items = _items()
    kit.build(items, kit.plant(items, 3, random.Random(1)), tmp_path, seed=1, internal_only=False)
    key = json.loads((tmp_path / "key.json").read_text())
    with open(tmp_path / "r.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["item_id", "reviewer", "answer"])
        for iid, v in key.items():
            w.writerow([iid, "careful", "yes" if v["truth"] == "right" else "no"])
            w.writerow([iid, "habitual", "yes"])
        w.writerow(["I999", "careful", "no"])  # unknown item: ignored
        w.writerow(["I001", "careful", "maybe"])  # not yes/no: ignored
    out = kit.score(tmp_path, tmp_path / "r.csv")
    assert "2 reviewer(s)" in out and "4/8 = 50%" in out and "below the line" in out
    assert "careful: 4/4 = 100% / 3/3 = 100%" in out and "habitual: 0/4 = 0% / 3/3 = 100%" in out


def test_score_takes_the_key_from_another_place(tmp_path):
    items = _items()
    kit.build(items, [], tmp_path / "kit", seed=1, internal_only=False)
    (tmp_path / "key.json").write_text((tmp_path / "kit" / "key.json").read_text())
    (tmp_path / "kit" / "key.json").unlink()
    (tmp_path / "r.csv").write_text("item_id,reviewer,answer\nI001,a,yes\n")
    assert "Responses counted: 1" in kit.score(tmp_path / "kit", tmp_path / "r.csv", tmp_path / "key.json")
