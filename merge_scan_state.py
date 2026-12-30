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
    stats_a = base.get("alert_stats") if isinstance(base.get("alert_stats"), dict) else {}
    stats_b = incoming.get("alert_stats") if isinstance(incoming.get("alert_stats"), dict) else {}
    if stats_a or stats_b:
        open_merged = _merge_dict(stats_a.get("open"), stats_b.get("open"))
        closed = list(stats_a.get("closed") or [])
        seen = {(row.get("ca"), row.get("ts")) for row in closed if isinstance(row, dict)}
        for row in stats_b.get("closed") or []:
            if isinstance(row, dict) and (row.get("ca"), row.get("ts")) not in seen:
                closed.append(row)
        out["alert_stats"] = {"open": open_merged, "closed": closed[-200:]}
    for key, val in (incoming or {}).items():
        if key in ("alerted", "call_log", "checked"):
            continue
        out[key] = val
    try:
        import brag_block
        out["bragged_cas"] = brag_block.merge_books(base.get("bragged_cas"), incoming.get("bragged_cas"))
    except Exception:
        merged_brag = dict(base.get("bragged_cas") or {})
        merged_brag.update(incoming.get("bragged_cas") or {})
        if merged_brag:
            out["bragged_cas"] = merged_brag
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
