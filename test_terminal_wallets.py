"""Offline terminal-wallet parsing, buy clustering, and launch flags. No network."""
import terminal_wallets as tw


def test_wallet_list_counts_and_groups():
    rows = tw.load_wallets()
    groups = {}
    for row in rows:
        groups[row["group"]] = groups.get(row["group"], 0) + 1
    assert groups["devs"] == 68
    assert groups["traders"] == 33
    assert groups["big_kols"] == 16
    assert len({row["wallet"] for row in rows}) == 68 + 33 + 16


def test_two_wallets_required():
    now = 1_800_000_000
    one = [
        {"mint": "MintA", "wallet": "W1", "name": "Sheep", "ts": now - 60},
        {"mint": "MintA", "wallet": "W1", "name": "Sheep", "ts": now - 30},
    ]
    assert tw.flag_buys(one, now) == []
    two = one + [{"mint": "MintA", "wallet": "W2", "name": "Ansem", "ts": now - 10}]
    flagged = tw.flag_buys(two, now)
    assert len(flagged) == 1 and flagged[0]["mint"] == "MintA"
    old = [
        {"mint": "MintB", "wallet": "W1", "name": "Sheep", "ts": now - 4000},
        {"mint": "MintB", "wallet": "W2", "name": "Ansem", "ts": now - 10},
    ]
    assert tw.flag_buys(old, now) == []


def test_launch_and_buy_deltas():
    wallet = "DevWallet111111111111111111111111111111111"
    mint = "NewMint11111111111111111111111111111111111"
    tx = {
        "meta": {
            "logMessages": ["Program log: Instruction: Create"],
            "preTokenBalances": [],
            "postTokenBalances": [{
                "owner": wallet, "mint": mint,
                "uiTokenAmount": {"uiAmount": 1000},
            }],
        }
    }
    deltas = tw.wallet_deltas(tx, wallet)
    assert deltas[mint] == 1000
    assert tw.looks_like_launch(tx, wallet, deltas) == [mint]
    assert tw.bought_mints(deltas) == [mint]


if __name__ == "__main__":
    test_wallet_list_counts_and_groups()
    test_two_wallets_required()
    test_launch_and_buy_deltas()
    print("terminal wallet tests ok")
