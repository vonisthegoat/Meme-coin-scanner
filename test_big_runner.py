"""Offline Big Runner scaling, run-start, and cooldown checks."""
import big_runner
import runstart


def test_scaled_minimums():
    assert big_runner.scaled_holders_min(150_000) < 2_000
    assert big_runner.scaled_holders_min(150_000) >= 200
    assert big_runner.scaled_holders_min(1_800_000) == 2_000
    assert big_runner.scaled_liq_min(150_000) == 15_000
    assert big_runner.scaled_liq_min(1_800_000) == 75_000
    assert big_runner.safety_limits(1_800_000)["insider_include_large"] is True


def test_run_start_and_late_entry():
    start = dict(
        ca="Mint", mc=150_000, liq=20_000, v1=40_000, v5=8_000, v6=60_000,
        b1=80, s1=40, b5=20, s5=8, m5=4, m15=6, h1=18, h6=40,
    )
    ok, why = runstart.check(start)
    assert ok, why
    late = dict(start, h6=260, m5=-6, b5=5, s5=12)
    ok, why = runstart.check(late)
    assert not ok
    dumped = dict(start, mc=100_000)
    state = {"mc_highs": {"Mint": {"high": 150_000, "ts": 1}}}
    ok, why = runstart.check(dumped, state=state)
    assert not ok and "peak" in why


def test_cooldown_unless_ath():
    state = {}
    big_runner.mark_posted(state, "Mint", 100_000, now=1_000)
    blocked, why = big_runner.cooldown_blocks(state, "Mint", 90_000, now=1_000 + 3600)
    assert blocked and "cooldown" in why
    blocked, why = big_runner.cooldown_blocks(state, "Mint", 130_000, now=1_000 + 3600)
    assert not blocked


if __name__ == "__main__":
    test_scaled_minimums()
    test_run_start_and_late_entry()
    test_cooldown_unless_ath()
    print("big runner tests ok")
