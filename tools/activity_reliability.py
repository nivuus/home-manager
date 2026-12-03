#!/usr/bin/env python3
"""Per-activity reliability of the activity model, read from its label file.

The label file is JSON lines, one per answered (or expired) question, in two
shapes that share the fields read here: `predicted`, `confidence`, `truth`
and `asked_at` at the top level. Bed-sensor labels also carry the raw model
answer under `answer`; its top-level copy is what is read, so both shapes are
counted the same way. Lines that are not JSON objects (the banner the notify
file platform writes) are skipped and counted.

Rows are grouped by the PREDICTED activity: precision is the share of
predictions at or above the threshold that the label confirms. A row whose
`truth` is null was never answered and is not a label.

An activity is reliable when it has at least `min_labels` labels, at least
one of them at night if it is listed as able to happen at night, and a
precision of at least `min_precision`.

Run: python3 tools/activity_reliability.py <labels.jsonl> \
         --threshold 0.85 --min-labels 30 --min-precision 0.9
"""
import argparse
import datetime
import json
import sys

DEFAULT_NIGHT = (22, 7)


class LabelError(ValueError):
    """A label row that cannot be counted without guessing."""


def _confidence(row):
    value = row.get("confidence")
    if isinstance(value, bool) or value is None:
        raise LabelError(f"row {row.get('id')!r} has no usable confidence: "
                         f"{value!r}")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise LabelError(f"row {row.get('id')!r} has no usable confidence: "
                         f"{value!r}") from None


def _is_night(row, night):
    """Local hour of `asked_at`, in the offset it was written with."""
    hour = datetime.datetime.fromisoformat(row["asked_at"]).hour
    start, end = night
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end


def reliability(rows, threshold, night=DEFAULT_NIGHT):
    """Return {activity: {labels, labels_night, correct, precision}}.

    Every activity seen as predicted or as truth in an answered row is
    listed, so one with no qualifying label shows as zero rather than
    missing. `precision` is None when there is no label.
    """
    report = {}

    def entry(activity):
        return report.setdefault(activity, {"labels": 0, "labels_night": 0,
                                            "correct": 0, "precision": None})

    for row in rows:
        truth = row.get("truth")
        if truth is None:
            continue
        predicted = row["predicted"]
        entry(truth)
        stats = entry(predicted)
        if _confidence(row) < threshold:
            continue
        stats["labels"] += 1
        stats["labels_night"] += _is_night(row, night)
        stats["correct"] += truth == predicted
    for stats in report.values():
        if stats["labels"]:
            stats["precision"] = stats["correct"] / stats["labels"]
    return report


def is_reliable(activity, stats, min_labels, min_precision,
                night_activities):
    if not stats["labels"] or stats["labels"] < min_labels:
        return False
    if activity in night_activities and not stats["labels_night"]:
        return False
    return stats["precision"] >= min_precision


def load(path):
    """Return (rows, skipped): JSON-object lines, and the count of others."""
    rows, skipped = [], 0
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if isinstance(value, dict):
                rows.append(value)
            else:
                skipped += 1
    return rows, skipped


def _hour(text):
    hour = int(text)
    if not 0 <= hour <= 23:
        raise argparse.ArgumentTypeError(f"not an hour: {text}")
    return hour


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Per-activity reliability of the activity model.")
    parser.add_argument("labels", help="label file (JSON lines)")
    parser.add_argument("--threshold", type=float, default=0.85,
                        help="minimum top-level confidence (default 0.85)")
    parser.add_argument("--min-labels", type=int, default=30,
                        help="labels needed (default 30)")
    parser.add_argument("--min-precision", type=float, default=0.9,
                        help="precision needed (default 0.9)")
    parser.add_argument("--night-start", type=_hour, default=DEFAULT_NIGHT[0],
                        help="first night hour, local to asked_at "
                             "(default %(default)s)")
    parser.add_argument("--night-end", type=_hour, default=DEFAULT_NIGHT[1],
                        help="first hour after the night (default "
                             "%(default)s)")
    parser.add_argument("--night-activities", default="sleep",
                        help="comma-separated activities that need night "
                             "labels (default %(default)s)")
    args = parser.parse_args(argv)

    rows, skipped = load(args.labels)
    night_activities = {a for a in args.night_activities.split(",") if a}
    report = reliability(rows, args.threshold,
                         night=(args.night_start, args.night_end))
    unanswered = sum(1 for row in rows if row.get("truth") is None)

    header = ("activity", "labels", "night", "correct", "precision",
              "reliable")
    print("{:<18}{:>8}{:>8}{:>9}{:>11}{:>10}".format(*header))
    for activity in sorted(report):
        stats = report[activity]
        precision = ("-" if stats["precision"] is None
                     else f"{stats['precision']:.3f}")
        verdict = is_reliable(activity, stats, args.min_labels,
                              args.min_precision, night_activities)
        print("{:<18}{:>8}{:>8}{:>9}{:>11}{:>10}".format(
            activity, stats["labels"], stats["labels_night"],
            stats["correct"], precision, "yes" if verdict else "no"))
    print(f"\nthreshold {args.threshold}, min labels {args.min_labels}, "
          f"min precision {args.min_precision}, night "
          f"{args.night_start:02d}h-{args.night_end:02d}h for "
          f"{','.join(sorted(night_activities)) or 'none'}")
    print(f"{len(rows)} rows, {unanswered} unanswered, "
          f"{skipped} non-label lines skipped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
