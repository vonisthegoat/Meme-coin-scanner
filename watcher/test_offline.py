"""Offline checks for the watcher. No network, no Telegram."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import alert
import dex
import keywords
import safety
import sources

ELON = {
    "code": 200,
    "results": [
        {
            "id": "100",
            "text": "hello $DOGE",
            "url": "https://x.com/elonmusk/status/100",
            "created_timestamp": 1700000000,
            "media": {},
            "quote": {"text": "bitcoin looks ready", "media": {}},
        },
        {
            "id": "101",
            "text": "",
            "url": "https://x.com/elonmusk/status/101",
            "created_timestamp": 1700000100,
            "reposted_by": {"screen_name": "elonmusk"},
            "media": {"photos": [{"type": "photo", "url": "https://pbs.twimg.com/media/x.jpg"}]},
        },
    ],
}

TRUMP = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:truth="https://truthsocial.com/ns" xmlns:media="http://search.yahoo.com/mrss/" xmlns:archive="https://www.trumpstruth.org/rss-extensions">
  <channel>
    <item>
      <title><![CDATA[Image post from December 14, 2026]]></title>
      <link>https://www.trumpstruth.org/statuses/1</link>
      <description><![CDATA[<p></p><p><a href="https://example.com/a.jpg">View image</a></p>]]></description>
      <pubDate>Mon, 14 Dec 2026 11:11:33 +0000</pubDate>
      <truth:originalUrl>https://truthsocial.com/@realDonaldTrump/111</truth:originalUrl>
      <truth:originalId>111</truth:originalId>
      <archive:postType>original</archive:postType>
      <media:content url="https://example.com/a.jpg" medium="image" />
    </item>
    <item>
      <title><![CDATA[Bitcoin and the strategic reserve]]></title>
      <description><![CDATA[<p>Bitcoin and the strategic reserve are the future</p>]]></description>
      <pubDate>Mon, 14 Dec 2026 12:00:00 +0000</pubDate>
      <truth:originalUrl>https://truthsocial.com/@realDonaldTrump/222</truth:originalUrl>
      <truth:originalId>222</truth:originalId>
      <archive:postType>original</archive:postType>
    </item>
  </channel>
</rss>
"""


class CryptoTests(unittest.TestCase):
    def test_word_boundaries(self):
        self.assertEqual(keywords.crypto_hit("a solar solution"), "")
        self.assertEqual(keywords.crypto_hit("top secret section"), "")
        self.assertEqual(keywords.crypto_hit("only $5"), "")
        self.assertEqual(keywords.crypto_hit("wallets"), "")
        self.assertEqual(keywords.crypto_hit("pay with sol"), "sol")
        self.assertEqual(keywords.crypto_hit("ethereum mining"), "ethereum")

    def test_hits(self):
        self.assertEqual(keywords.crypto_hit("the SEC met today"), "sec")
        self.assertEqual(keywords.crypto_hit("I still like bitcoin"), "bitcoin")
        self.assertEqual(keywords.crypto_hit("send ETH now"), "eth")
        self.assertEqual(keywords.crypto_hit("ethereum only"), "ethereum")
        self.assertEqual(keywords.crypto_hit("World Liberty Financial"), "world liberty")
        self.assertEqual(keywords.crypto_hit("the strategic reserve"), "strategic reserve")
        self.assertEqual(keywords.crypto_hit("meme coin season"), "meme coin")
        self.assertEqual(keywords.crypto_hit("meme-coin season"), "meme-coin")
        self.assertEqual(keywords.crypto_hit("buy $MELANIA"), "$TICKER")
        self.assertEqual(keywords.crypto_hit("a token launch"), "token")

    def test_keywords_skip_names_keep_tickers(self):
        found = keywords.extract_keywords(
            'Elon likes $ELON and #Solana and BITCOIN "Department of Efficiency"'
        )
        lowered = [item.lower() for item in found]
        self.assertIn("elon", lowered)
        self.assertIn("solana", lowered)
        self.assertIn("bitcoin", lowered)
        self.assertTrue(any("department of efficiency" in item.lower() for item in found))
        self.assertNotIn("likes", lowered)


class SourceTests(unittest.TestCase):
    def test_elon_quote_and_image_only(self):
        posts = sources.parse_elon(ELON)
        self.assertEqual(len(posts), 2)
        self.assertIn("DOGE", posts[0]["scan_text"])
        self.assertIn("bitcoin", posts[0]["scan_text"])
        self.assertNotIn("quoted", [item.lower() for item in keywords.extract_keywords(posts[0]["scan_text"])])
        self.assertTrue(keywords.is_crypto_post(posts[0]["scan_text"]))
        self.assertEqual(posts[0]["url"], "https://x.com/elonmusk/status/100")
        self.assertTrue(posts[1]["image_only"])
        self.assertTrue(posts[1]["image"].endswith(".jpg"))
        self.assertIn("repost", posts[1]["who"])

    def test_trump_image_only_and_link(self):
        posts = sources.parse_trump(TRUMP)
        self.assertEqual(posts[0]["id"], "111")
        self.assertTrue(posts[0]["image_only"])
        self.assertEqual(posts[0]["url"], "https://truthsocial.com/@realDonaldTrump/111")
        self.assertEqual(keywords.extract_keywords(posts[0]["scan_text"]), [])
        self.assertEqual(keywords.crypto_hit(posts[1]["scan_text"]), "strategic reserve")
        self.assertIn("bitcoin", posts[1]["scan_text"].lower())
        self.assertIsNotNone(posts[1]["posted_at"])


class GateTests(unittest.TestCase):
    def _pair(self, created_ms, **over):
        pair = {
            "chainId": "solana",
            "pairCreatedAt": created_ms,
            "baseToken": {
                "address": "Mint111111111111111111111111111111111111111",
                "symbol": "DOGE",
                "name": "Doge Coin",
            },
            "quoteToken": {"address": dex.SOL_MINT},
            "liquidity": {"usd": 9000},
            "txns": {"m5": {"buys": 4, "sells": 1}, "h1": {"buys": 10, "sells": 3}},
        }
        pair.update(over)
        return pair

    def test_time_liquidity_and_buys(self):
        posted = 1_700_000_000
        near = self._pair((posted - 300) * 1000)
        self.assertIsNone(dex.gate_reason(near, "DOGE", posted))
        old = self._pair((posted - 11 * 60) * 1000)
        self.assertIn("before", dex.gate_reason(old, "DOGE", posted))
        thin = self._pair((posted - 60) * 1000, liquidity={"usd": 1000})
        self.assertIn("liq", dex.gate_reason(thin, "DOGE", posted))
        flat = self._pair((posted - 60) * 1000)
        flat["txns"] = {"m5": {"buys": 2, "sells": 2}, "h1": {"buys": 5, "sells": 1}}
        self.assertIn("5m", dex.gate_reason(flat, "DOGE", posted))
        missing = self._pair((posted - 60) * 1000)
        missing["txns"] = {}
        self.assertIn("missing", dex.gate_reason(missing, "DOGE", posted))

    def test_name_match(self):
        pair = self._pair(1)
        self.assertTrue(dex.matches_keyword(pair, "doge"))
        self.assertFalse(dex.matches_keyword(pair, "sol"))
        pair["baseToken"]["name"] = "Official Trump"
        pair["baseToken"]["symbol"] = "TRUMP"
        self.assertTrue(dex.matches_keyword(pair, "Trump"))

    def test_repump_allows_older_coins(self):
        posted = 1_700_000_000
        old = self._pair((posted - 5 * 24 * 3600) * 1000, priceChange={"m5": 4, "h1": 80})
        self.assertIn("before", dex.gate_reason(old, "DOGE", posted))
        self.assertIsNone(dex.repump_gate_reason(old, "DOGE"))
        equal = self._pair(posted * 1000, priceChange={"m5": 1, "h1": 10})
        equal["txns"] = {"m5": {"buys": 4, "sells": 4}, "h1": {"buys": 8, "sells": 8}}
        self.assertIsNone(dex.repump_gate_reason(equal, "DOGE"))
        dumped = self._pair(posted * 1000, priceChange={"m5": -31, "h1": 10})
        self.assertIn("dropped", dex.repump_gate_reason(dumped, "DOGE"))
        spike = self._pair(posted * 1000, priceChange={"m5": 50, "h1": 10})
        self.assertIn("spike", dex.repump_gate_reason(spike, "DOGE"))
        sells = self._pair(posted * 1000, priceChange={"m5": 2, "h1": 10})
        sells["txns"] = {"m5": {"buys": 1, "sells": 3}, "h1": {"buys": 10, "sells": 4}}
        self.assertIn("5m", dex.repump_gate_reason(sells, "DOGE"))
        missing = self._pair(posted * 1000)
        self.assertIn("missing", dex.repump_gate_reason(missing, "DOGE"))
        self.assertIn("mismatch", dex.repump_gate_reason(old, "PEPE"))


def _base_report():
    return {
        "creator": "DevWallet",
        "creatorBalance": 0,
        "insiderNetworks": [],
        "risks": [],
        "rugged": False,
        "mintAuthority": None,
        "freezeAuthority": None,
        "topHolders": [
            {"address": "h1", "owner": "o1", "pct": 1.0},
            {"address": "h2", "owner": "o2", "pct": 1.2},
        ],
        "markets": [{
            "marketType": "pump_fun",
            "pubkey": "pool",
            "liquidityA": "poolA",
            "liquidityB": "poolB",
            "lp": {"lpLockedPct": 100},
        }],
        "token": {"supply": 1_000_000},
        "knownAccounts": {},
        "score_normalised": 21,
        "totalHolders": 40,
    }


class SafetyTests(unittest.TestCase):
    def test_pass_and_blocks(self):
        mint = "Mint111111111111111111111111111111111111111"
        ok, reason, info = safety.evaluate(_base_report(), mint, rpc_fetcher=lambda _m: None)
        self.assertTrue(ok, reason)
        self.assertLessEqual(info["top_wallet"], 5)
        self.assertEqual(info["holders_source"], "rugcheck")
        report = _base_report()
        report["topHolders"][0]["pct"] = 6
        ok, reason, _info = safety.evaluate(report, mint, rpc_fetcher=lambda _m: None)
        self.assertFalse(ok)
        self.assertIn("top wallet", reason)
        report = _base_report()
        report["creatorBalance"] = 60_000  # 6% of 1_000_000
        ok, reason, _info = safety.evaluate(report, mint, rpc_fetcher=lambda _m: None)
        self.assertFalse(ok)
        self.assertIn("creator", reason)
        report = _base_report()
        report["topHolders"] = []
        ok, reason, _info = safety.evaluate(report, mint, rpc_fetcher=lambda _m: None)
        self.assertFalse(ok)
        self.assertIn("holder", reason.lower())
        bare = {"risks": []}
        ok, reason, _info = safety.evaluate(bare, mint)
        self.assertFalse(ok)
        self.assertIn("missing", reason)

    def test_distributed_bundle_on_holders(self):
        # Spread more than ±5% so this is the even-band pattern, not the same-balance one.
        report = _base_report()
        report["topHolders"] = [
            {"address": f"h{i}", "owner": f"o{i}", "pct": 0.40 * (1.04 ** i)}
            for i in range(12)
        ]
        ok, reason, _info = safety.evaluate(report, "Mint111", rpc_fetcher=lambda _m: None)
        self.assertFalse(ok)
        self.assertIn("distributed bundle", reason)

    def test_same_balance_bundle(self):
        pcts = [1.0, 1.01, 0.99, 1.02, 0.98, 1.0]
        found = safety.bundle_findings(pcts)
        self.assertTrue(any("same-balance" in item for item in found))


class AlertTests(unittest.TestCase):
    def test_crypto_and_coin_cards(self):
        watch = {
            "who": "Elon Musk",
            "text": "bitcoin to the moon",
            "url": "https://x.com/elonmusk/status/100",
            "posted_at": 1700000000,
            "image": "https://pbs.twimg.com/media/x.jpg",
        }
        text = alert.build_crypto(watch)
        self.assertIn(alert.CRYPTO_TAG, text)
        import watch as watch_mod
        delivered = []
        orig = alert.deliver
        alert.deliver = lambda *args, **kwargs: delivered.append(args) or True
        try:
            store = watch_mod.Store({"crypto_posted": []}, persist=False)
            watch_mod.send_crypto(store, {
                "id": "100",
                "source": "elon",
                "crypto_term": "bitcoin",
                "text": "bitcoin to the moon",
                "image": "",
            }, live=True)
        finally:
            alert.deliver = orig
        self.assertEqual(delivered, [])
        self.assertIn("100", store.data["crypto_posted"])
        self.assertIn("Elon Musk", text)
        self.assertIn("bitcoin to the moon", text)
        self.assertIn("x.com/elonmusk/status/100", text)
        metrics = {
            "ca": "Mint111111111111111111111111111111111111111",
            "name": "Doge",
            "sym": "DOGE",
            "mc": 12000,
            "liq": 9000,
            "age_min": 6,
            "m5_buys": 4,
            "m5_sells": 1,
            "h1_buys": 10,
            "h1_sells": 3,
            "url": "https://dexscreener.com/solana/pair",
        }
        info = {
            "creator_pct": 0.4,
            "insiders": 0.2,
            "top_wallet": 1.0,
            "top10": 4.0,
            "rpc_top": 1.0,
            "rpc_top10": 3.0,
            "bundle": "top 2 holders checked, no same-balance or distributed bundle",
            "mint_off": True,
            "freeze_off": True,
            "lp": "100% locked/burned (pump_fun)",
            "score": 21,
        }
        card = alert.build_coin(watch, metrics, info, "DOGE")
        self.assertIn(alert.COIN_TAG, card)
        self.assertNotIn("RE-PUMP", card)
        again = alert.build_coin(watch, metrics, info, "DOGE", repump=True)
        self.assertTrue(again.startswith("<b>🔁 RE-PUMP — Elon tweeted again</b>"))
        self.assertIn("Safety Check", again)
        self.assertEqual(keywords.repump_header("Donald Trump"), "🔁 RE-PUMP — Trump posted again")
        self.assertEqual(keywords.repump_header("whale"), "🔁 RE-PUMP — whale posted")
        self.assertIn("<code>", card)
        self.assertIn("Safety Check", card)
        self.assertIn("✅", card)
        self.assertIn("DOGE", card)
        self.assertIn("Elon Musk", card)
        board = alert.coin_keyboard(metrics["ca"], metrics["url"], watch["url"])
        blob = str(board)
        self.assertIn("https://axiom.trade/t/" + metrics["ca"] + "?ref=d2op", blob)
        self.assertIn("https://fomo.family/tokens/solana/" + metrics["ca"] + "?ref=d2op", blob)
        self.assertIn("https://phantom.com/tokens/solana/" + metrics["ca"], blob)
        self.assertNotIn("axiom.trade/@d2op", blob)
        self.assertNotIn("fomo.family/r/d2op", blob)
        self.assertIn("https://pump.fun/coin/" + metrics["ca"], blob)
        self.assertIn("Chart", blob)


if __name__ == "__main__":
    unittest.main()
