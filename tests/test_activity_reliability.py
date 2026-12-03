#!/usr/bin/env python3
"""Per-activity reliability of the activity model, read from its label file.

An activity may drive an automation once it has at least 30 labels, night
labels included when it can happen at night, and a precision of at least 0.9
at the chosen threshold. These tests pin how rows are counted: grouped by
the predicted activity, only at or above the threshold, unanswered rows left
out, both label shapes (answered question, bed-sensor label) read the same
way.

All rows here are synthetic.

Run: python3 tests/test_activity_reliability.py
"""
import json
import pathlib
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
TOOL = REPO / "tools" / "activity_reliability.py"
sys.path.insert(0, str(REPO / "tools"))
import activity_reliability as ar  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def row(predicted, truth, confidence, hour=14):
    """An answered question, the shape the phone labels are written in."""
    return {"taxonomy": 2, "id": 1,
            "asked_at": f"2026-01-10T{hour:02d}:00:00+01:00",
            "predicted": predicted, "confidence": confidence,
            "probabilities": {predicted: confidence},
            "truth": truth, "via": "button"}


def bed_row(predicted, confidence, hour=2):
    """A bed-sensor label: same top-level fields plus the raw answer."""
    answer = {"state": predicted, "confidence": confidence,
              "probabilities": {predicted: confidence}}
    return {"taxonomy": 2, "id": 2,
            "asked_at": f"2026-01-10T{hour:02d}:00:00+01:00",
            "predicted": predicted, "confidence": confidence,
            "probabilities": answer["probabilities"],
            "truth": "sleep", "via": "bed_sensor",
            "label": "sleep", "source": "bed_sensor", "answer": answer}


# --- 30 sleep labels, 28 right: precision 0.933, reliable -------------------
rows = ([row("sleep", "sleep", 0.9, hour=1) for _ in range(28)]
        + [row("sleep", "screen", 0.9, hour=23) for _ in range(2)])
report = ar.reliability(rows, 0.85)
sleep = report["sleep"]
check("30 sleep labels counted", sleep["labels"], 30)
check("all of them at night", sleep["labels_night"], 30)
check("28 correct", sleep["correct"], 28)
check("precision 28/30", round(sleep["precision"], 3), 0.933)
check("30 labels at 0.933 are reliable",
      ar.is_reliable("sleep", sleep, min_labels=30, min_precision=0.9,
                     night_activities={"sleep"}), True)

# --- 29 labels are not enough ----------------------------------------------
sleep29 = ar.reliability(rows[:29], 0.85)["sleep"]
check("29 labels counted", sleep29["labels"], 29)
check("29 labels are not reliable",
      ar.is_reliable("sleep", sleep29, min_labels=30, min_precision=0.9,
                     night_activities={"sleep"}), False)

# --- below the threshold a row is left out; at it, it counts ----------------
report = ar.reliability([row("work", "work", 0.849),
                         row("work", "work", 0.85)], 0.85)
check("a row under the threshold is excluded", report["work"]["labels"], 1)

# --- an unanswered question is not a label ---------------------------------
report = ar.reliability([row("work", None, 0.9), row("work", "work", 0.9)],
                        0.5)
check("an unanswered row is not counted", report["work"]["labels"], 1)
check("nor counted wrong", report["work"]["precision"], 1.0)

# --- a wrong prediction is a miss for the predicted activity ----------------
report = ar.reliability([bed_row("screen", 0.9)], 0.5)
check("a bed label predicted screen counts against screen",
      (report["screen"]["labels"], report["screen"]["correct"]), (1, 0))
check("the true activity is still listed", "sleep" in report, True)
check("with no label of its own", report["sleep"]["labels"], 0)
check("and no precision", report["sleep"]["precision"], None)
check("an activity without labels is never reliable",
      ar.is_reliable("sleep", report["sleep"], min_labels=0,
                     min_precision=0.0, night_activities=set()), False)

# --- bed-sensor rows: top-level confidence, numeric string accepted ---------
report = ar.reliability([bed_row("sleep", "0.95"), bed_row("sleep", 0.95)],
                        0.9)
check("both bed rows counted", report["sleep"]["labels"], 2)
check("both at night", report["sleep"]["labels_night"], 2)

# --- night is read on the local hour of asked_at, over a set window ---------
report = ar.reliability([row("sleep", "sleep", 0.9, hour=21),
                         row("sleep", "sleep", 0.9, hour=22),
                         row("sleep", "sleep", 0.9, hour=6),
                         row("sleep", "sleep", 0.9, hour=7)], 0.5)
check("22:00 and 06:00 are night, 21:00 and 07:00 are not",
      report["sleep"]["labels_night"], 2)
report = ar.reliability([row("sleep", "sleep", 0.9, hour=21)], 0.5,
                        night=(20, 5))
check("the window is configurable", report["sleep"]["labels_night"], 1)

# --- an activity that must be seen at night needs night labels --------------
day_only = ar.reliability([row("sleep", "sleep", 0.9, hour=14)] * 30, 0.5)
check("sleep without night labels is not reliable",
      ar.is_reliable("sleep", day_only["sleep"], min_labels=30,
                     min_precision=0.9, night_activities={"sleep"}), False)
check("an activity not required at night does not need them",
      ar.is_reliable("sleep", day_only["sleep"], min_labels=30,
                     min_precision=0.9, night_activities=set()), True)

# --- a row without a usable confidence is refused, not guessed --------------
try:
    ar.reliability([row("work", "work", None)], 0.5)
    failures.append("a row without confidence was accepted")
except ar.LabelError:
    pass

# --- CLI: banner lines skipped and counted, table printed, exit 0 -----------
with tempfile.TemporaryDirectory() as tmp:
    path = pathlib.Path(tmp) / "labels.jsonl"
    lines = ["Log started: 2026-01-10", "-" * 20]
    lines += [json.dumps(row("sleep", "sleep", 0.9, hour=2))] * 30
    lines += [json.dumps(row("work", "screen", 0.9))]
    lines += [json.dumps(row("work", None, 0.9))]
    path.write_text("\n".join(lines) + "\n")
    proc = subprocess.run(
        [sys.executable, str(TOOL), str(path), "--threshold", "0.85",
         "--min-labels", "30", "--min-precision", "0.9"],
        capture_output=True, text=True)
    check("the CLI exits 0", proc.returncode, 0)
    table = {line.split()[0]: line.split() for line in proc.stdout.splitlines()
             if line.split()}
    check("a header row with the verdict column",
          table.get("activity", [None])[-1], "reliable")
    check("sleep is reliable", table.get("sleep", [None])[-1], "yes")
    check("work is not", table.get("work", [None])[-1], "no")
    check("screen is listed with no precision",
          table.get("screen", [None] * 5)[4], "-")
    check("the banner lines are reported as skipped",
          "2 non-label lines skipped" in proc.stdout, True)
    check("the unanswered row is reported",
          "1 unanswered" in proc.stdout, True)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_activity_reliability: OK")
