"""Closed-call dedupe and one-post-per-CA checks."""
import statsbook


CA = "9jW23gDKP1SD77bcymbp9eYiea16fvSCDS1AWQyipump"


def test_closed_rows_dedupe_same_call():
    state = {
        "alerted": {CA: {"ca": CA, "sym": "WORTHLESS", "mc": 61726, "ts": 100.0, "lane": "bundle_sold"}},
        "alert_stats": {
            "open": {},
            "closed": [
                {"ca": CA, "sym": "WORTHLESS", "ts": 100.0, "entry_mc": 61726, "peak_mc": 70000, "closed_ts": 1},
                {"ca": CA, "sym": "WORTHLESS", "ts": 100.0, "entry_mc": 61726, "peak_mc": 74471, "closed_ts": 2},
                {"ca": CA, "sym": "WORTHLESS", "ts": 100.0, "entry_mc": 61726, "peak_mc": 71000, "closed_ts": 3},
                {"ca": CA, "sym": "WORTHLESS", "ts": 100.0, "entry_mc": 61726, "peak_mc": 72000, "closed_ts": 4},
            ],
        },
    }
    removed = statsbook.dedupe_closed(state)
    assert removed == 3
    assert len(state["alert_stats"]["closed"]) == 1
    assert state["alert_stats"]["closed"][0]["peak_mc"] == 74471


def test_closed_call_is_not_reopened():
    state = {
        "alerted": {CA: {"ca": CA, "sym": "WORTHLESS", "mc": 61726, "ts": 100.0, "last_mc": 26000, "peak_mc": 74471}},
        "alert_stats": {
            "open": {},
            "closed": [{"ca": CA, "sym": "WORTHLESS", "ts": 100.0, "entry_mc": 61726, "status": "closed"}],
        },
    }
    statsbook.track_open_prices(state, lambda _cas: {}, now=100.0 + 30 * 3600)
    assert CA not in state["alert_stats"]["open"]
    statsbook.refresh(state, now=100.0 + 30 * 3600)
    assert len(state["alert_stats"]["closed"]) == 1


if __name__ == "__main__":
    test_closed_rows_dedupe_same_call()
    test_closed_call_is_not_reopened()
    print("dedupe tests ok")
