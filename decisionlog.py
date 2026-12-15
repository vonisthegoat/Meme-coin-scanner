"""Pass/fail reasons for every candidate the lanes judge. Trimmed on each flush."""
import csv
import json
import os
import time

import settings

HERE = os.path.dirname(os.path.abspath(__file__))
JSON_PATH = os.environ.get("DECISION_LOG") or os.path.join(HERE, "logs", "decisions.json")
CSV_PATH = os.environ.get("DECISION_CSV") or os.path.join(HERE, "logs", "decisions.csv")
_BUFFER = []
_FIELDS = ("ts", "lane", "ca", "sym", "verdict", "reason", "score")


def record(lane, ca, sym, verdict, reason, score=None):
    _BUFFER.append({
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "lane": str(lane or ""),
        "ca": str(ca or ""),
        "sym": str(sym or ""),
        "verdict": str(verdict or ""),
        "reason": " ".join(str(reason or "").split())[:240],
        "score": None if score is None else round(float(score), 4),
    })


def _keep():
    try:
        return max(20, int(settings.section("logs").get("keep") or 300))
    except (TypeError, ValueError):
        return 300


def _read(path):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _json_path():
    return os.environ.get("DECISION_LOG") or JSON_PATH


def _csv_path():
    return os.environ.get("DECISION_CSV") or CSV_PATH


def flush():
    """Write the buffered rows plus the previous file, keeping the newest rows."""
    if not _BUFFER:
        return 0
    path = _json_path()
    rows = [row for row in _read(path) if isinstance(row, dict)]
    rows.extend(_BUFFER)
    rows = rows[-_keep():]
    _BUFFER.clear()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(rows, f, indent=1)
        f.write("\n")
    with open(_csv_path(), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def reset_buffer():
    _BUFFER.clear()


def buffered():
    return list(_BUFFER)
