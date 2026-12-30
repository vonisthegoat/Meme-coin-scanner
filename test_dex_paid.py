"""Dex paid is a plus signal only."""
import dex_paid
import scanner


def test_orders_and_profile():
    assert dex_paid._paid_from_orders({"orders": [{"type": "tokenProfile", "status": "approved"}], "boosts": []})
    assert dex_paid._paid_from_orders({"orders": [], "boosts": [{"amount": 30}]})
    assert not dex_paid._paid_from_orders({"orders": [], "boosts": []})
    assert dex_paid._paid_from_pair({"info": {"header": "https://cdn.example/h.png"}})
    assert not dex_paid._paid_from_pair({"info": {}})


def test_paid_raises_score_only():
    plain = dict(mc=40_000, age_min=20, b1=20, s1=10, liq=18_000, m5=4.0)
    paid = dict(plain, dex_paid=True)
    info = {"holders": 200, "top10": 12, "insiders": 1}
    assert scanner.rank_score(paid, info) > scanner.rank_score(plain, info)
    assert scanner.confidence(paid, info) >= scanner.confidence(plain, info)


if __name__ == "__main__":
    test_orders_and_profile()
    test_paid_raises_score_only()
    print("dex paid tests ok")
