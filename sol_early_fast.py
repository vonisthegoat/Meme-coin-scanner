#!/usr/bin/env python3
"""Fast SOL Early Trending poll. Shares state.json with the main scan.

No Telegram token is printed. If t.me is down, this pass exits quietly.
"""
import os
import sys

import scanner
import sol_early_trending


def main():
    scanner.DRY_RUN = os.environ.get("DRY_RUN", "") == "1"
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = ""
    try:
        import links
        chat_id = links.vip_chat_id()
    except Exception:
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not scanner.DRY_RUN and (not token or not chat_id):
        print("sol-early-fast: telegram is not configured, skip", flush=True)
        return 0
    state = scanner.load_state()
    try:
        import brag_block
        brag_block.harvest_watched(state, scanner, log=print)
    except Exception as exc:
        print("sol-early-fast: brag harvest skipped", type(exc).__name__, flush=True)
    try:
        sol_early_trending.run(state, scanner, token, chat_id, scanner.DRY_RUN)
    except Exception as exc:
        print("sol-early-fast: skipped", type(exc).__name__, flush=True)
        return 0
    try:
        import statsbook
        statsbook.track_open_prices(
            state,
            lambda cas: sol_early_trending.price_lookup(
                scanner, cas,
                {ca: (rec or {}).get("chain") for ca, rec in (state.get("alerted") or {}).items()},
            ),
        )
        statsbook.refresh(state)
    except Exception as exc:
        print("sol-early-fast: stats skipped", type(exc).__name__, flush=True)
    if not scanner.DRY_RUN or os.environ.get("STATE_PATH"):
        scanner.save_state(state)
    try:
        import decisionlog
        decisionlog.flush()
    except Exception:
        pass
    print("sol-early-fast: ok", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
