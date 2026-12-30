"""Offline X watch parse, ticker strictness, and tweet tagging."""
import x_watch
import narratives
import postgate


CA = "6n4ev4EuFt4E782kJm4kg4D1ENVJmPCzwSA9WiqaGrHh"


def test_extract_ca_link_and_ticker():
    row = {"text": f"new ape https://pump.fun/coin/{CA}", "raw_text": ""}
    mentions = x_watch.extract_mentions(row)
    assert mentions and mentions[0]["cas"] == [CA]
    ticker_only = x_watch.extract_mentions({"text": "watching $MAX here"})
    assert ticker_only and ticker_only[0]["ticker"] == "MAX" and ticker_only[0]["cas"] == []
    assert x_watch.extract_mentions({"text": "$44,000 then $36,500"}) == []
    bare = x_watch.extract_mentions({"text": f"CA {CA}"})
    assert bare and bare[0]["cas"] == [CA]
    evm = x_watch.extract_mentions({"text": "robinhood:0xa1d07be84428d97fe4ba1b1827f6916368f340de"})
    assert not any(m.get("cas") for m in evm)


def test_accounts_include_watcher_and_kols():
    accounts = x_watch.load_accounts()
    assert "elonmusk" in accounts
    assert "Cupseyy" in accounts
    assert len(accounts) >= 400


def test_x_watch_counts_as_real_tweet_while_search_is_off():
    narratives.set_x_data_unavailable(True)
    try:
        metrics = {
            "ca": CA, "source": "x_watch:Cupseyy", "x_watch": True,
            "tweet_url": "https://x.com/Cupseyy/status/1", "tweet_handle": "Cupseyy",
            "tweet_views": 10,
        }
        assert narratives.tweet_reason_ok(metrics)
        assert postgate.tied_to_real_tweet(metrics)
        ok, why, _ = narratives.verifiable_reason(metrics, {})
        assert ok, why
    finally:
        narratives.set_x_data_unavailable(False)


if __name__ == "__main__":
    test_extract_ca_link_and_ticker()
    test_accounts_include_watcher_and_kols()
    test_x_watch_counts_as_real_tweet_while_search_is_off()
    print("x watch tests ok")
