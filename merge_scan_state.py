#!/usr/bin/env python3
"""Merge two state.json copies so the main scan and the fast path do not drop calls."""
import json
import sys


def _load(path):
    try:
        with open(path) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _merge_dict(a, b):
    out = dict(a or {})
    for key, val in (b or {}).items():
        if key not in out:
            out[key] = val
        elif isinstance(out[key], dict) and isinstance(val, dict):
            merged = dict(out[key])
            merged.update(val)
            out[key] = merged
        else:
            out[key] = val
    return out


def merge(base, incoming):
    out = dict(base or {})
    for key in ("alerted", "call_log", "checked"):
        out[key] = _merge_dict(base.get(key), incoming.get(key))
    for key, val in (incoming or {}).items():
        if key in ("alerted", "call_log", "checked"):
            continue
        out[key] = val
    sol_a = (base.get("sol_early_trending") or {}) if isinstance(base.get("sol_early_trending"), dict) else {}
    sol_b = (incoming.get("sol_early_trending") or {}) if isinstance(incoming.get("sol_early_trending"), dict) else {}
    if sol_a or sol_b:
        merged = dict(sol_a)
        merged.update(sol_b)
        merged["last_post_id"] = max(int(sol_a.get("last_post_id") or 0), int(sol_b.get("last_post_id") or 0))
        out["sol_early_trending"] = merged
    return out


def main():
    if len(sys.argv) != 4:
        print("usage: merge_scan_state.py base incoming out")
        return 2
    merged = merge(_load(sys.argv[1]), _load(sys.argv[2]))
    with open(sys.argv[3], "w") as handle:
        json.dump(merged, handle, indent=1, sort_keys=True)
        handle.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
