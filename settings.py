"""One config file for the new lanes. Scanner THRESHOLDS in scanner.py stay as they are.

Missing keys fall back to the defaults below. A broken file does not crash the
scan: the new lanes log it and use these defaults, which match config.json.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.environ.get("SCANNER_CONFIG") or os.path.join(HERE, "config.json")

DEFAULTS = {
    "holders": {
        "single_max_pct": 5.0,
        "top10_max_pct": 25.0,
        "dev_max_pct": 5.0,
        "insider_max_pct": 10.0,
    },
    "phantom": {
        "candidate_cap": 1000,
        "liq_min_dex": 150000,
        "liq_min_social": 100000,
        "buy_sell_ratio": 1.2,
        "min_sells_each_window": 1,
        "spike_cap_m5": 25.0,
        "spike_cap_m15": 40.0,
        "near_high_max_drop": 15.0,
        "buy_accel_ratio": 1.05,
        "volume_rise_ratio": 1.0,
        "sell_accel_factor": 1.5,
        "min_unique_buyers": 20,
        "max_buys_per_buyer": 8,
        "stale_minutes": 5,
        "abnormal_vol_vs_mc": 8,
        "abnormal_vol_vs_liq": 25,
        "wash_vol_vs_liq": 5,
        "max_posts_per_run": 1,
        "enrich_finalists": 8,
        "search_queries": ["pump", "pumpswap", "meme", "pepe", "bonk", "inu", "dog", "cat", "ai", "wif", "frog", "moon", "doge", "elon", "trump"],
        "weights": {
            "liquidity": 0.16,
            "social": 0.12,
            "buy": 0.18,
            "sell": 0.10,
            "volume": 0.12,
            "consistency": 0.12,
            "price": 0.12,
            "fresh": 0.08,
        },
    },
    "paper": {
        "size_usd": 10,
        "stop_loss_pct": 15,
        "round_hours": 24,
        "live_execution": False,
    },
    "early": {
        "mc_min": 5000,
        "mc_max": 120000,
        "age_min_minutes": 2,
        "age_max_minutes": 1440,
        "m5_buy_sell_ratio": 1.1,
        "min_m5_buys": 5,
        "min_fill_rate": 0.02,
        "require_socials": True,
        "max_posts_per_day": 6,
        "max_posts_per_run": 1,
        "mc_rise_checks": 1,
        "dev_max_pct": 5.0,
        "hold_minutes": "Hold: about 10–20 minutes",
        "socials_or_burst": True,
        "burst_min_tx_2m": 60,
        "burst_ratio": 3.0,
        "burst_sustained_per_min": 60,
        "rpc_checks_per_run": 8,
        "watch_minutes": 90,
        "watch_refetch_cap": 30,
    },
    "elon_trump": {
        "keywords": ["elon", "trump", "elonmusk", "realdonaldtrump"],
    },
    "alerts": {
        "hold_line": "Hold: about 15–30 minutes",
        "axiom_url": "https://axiom.trade/@d2op",
        "fomo_url": "https://fomo.family/r/d2op",
    },
    "logs": {"keep": 300},
}


def _merge(base, over):
    out = dict(base)
    if not isinstance(over, dict):
        return out
    for key, val in over.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], val)
        else:
            out[key] = val
    return out


def load(path=None):
    """Parsed config. Never raises. Never lowers a safety floor that is missing."""
    target = path or PATH
    try:
        with open(target) as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return _merge(DEFAULTS, raw)


def section(name, path=None):
    cfg = load(path)
    block = cfg.get(name)
    return block if isinstance(block, dict) else dict(DEFAULTS.get(name) or {})
