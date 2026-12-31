# Meme Coin Auto Scanner

Every 5 minutes this reads recent X posts for Solana, BNB Chain (`bsc`), Base (`base`), and Ink (`ink`) meme-coin contract addresses, checks the safety filters (market cap, liquidity, age, buys, RugCheck on Solana, GoPlus on BSC/Base, GeckoTerminal on Ink), and posts a coin that passes to your Telegram channel. It also still watches DexScreener and GeckoTerminal so a quiet stretch on X does not leave the scanner blind. No AI. No paid APIs. Runs on GitHub Actions, so your computer can be off.

**Make this repo public.** Public repos get unlimited free Actions minutes. A private repo's free monthly minutes won't cover a run every 5 minutes. Tokens stay in GitHub secrets, not in the code.

GitHub may start the 5-minute job a few minutes late, or skip one now and then. That is normal for Actions cron. If the repo has no activity for 60 days GitHub pauses the schedule (the state commits usually keep it alive; if it ever pauses, open **Actions** → **scan** → **Enable workflow**).

The scan schedule is on. A healthy loop commits `state.json` about every 5 minutes for up to about 6 hours, then dispatches the next loop so the hand-off does not wait on cron. Extra cron starts used to sit as waiters and then show **cancelled** when a newer waiter replaced them. Those cancelled runs never started a job. While `last_run` is fresh, a scan cron now exits immediately instead of queueing. The same skip applies to `sol-early` while `last_poll` is fresh, and to the watchdog while its long loop is already running. A live loop should not be cancelled just because the watchdog checkout is old: `state.json` is over 1 MB, so the watchdog refreshes it with git, and it leaves the scan alone if that refresh fails. If one run stays **In progress** and `state.json` `last_run` is more than 15 minutes old, that loop is stuck and is blocking the next one. Devon: **Actions** → **scan** → open that in-progress run → **Cancel workflow**, then **Run workflow**. The watchdog job loops for about 6 hours and cancels a stale scan when GitHub actually starts it. Its every-10-minute cron is often late.

## Will it run by itself after this is merged?

Yes, once the pull request is merged into `main`, as long as the **scan** workflow is enabled. You do not need a computer on. The schedule does not run on the pull request itself. Only `main` is on the timer.

It will not post, and the job will fail on purpose, until both of these are set:

1. Secret `TELEGRAM_BOT_TOKEN` (this repo already has one if alerts have been going out).
2. Variable or secret `TELEGRAM_CHAT_ID`. The channel id that used to be written in the code is `-1006049348166`. Put that value in the variable if that is still the VIP channel. The bot must be an admin there.

Official X search and TwitterAPI.io are off by default (`X_SEARCH_ENABLED = False` in `scanner.py`). There is no working free X search on this repo, so the scan does not call those APIs and `scan_health` does not count them as failures. Tweet and catalyst requirements stay skipped, and DexScreener / GeckoTerminal lists still run. If a repo variable `DRY_RUN` is `1`, it prints alerts and does not send them. Leave that variable unset (or delete it) to post for real.

After the merge, open **Actions** → **scan**. If nothing starts within about 15 minutes, click **Enable workflow**, then **Run workflow** once. Later runs are the 5-minute timer.

## 1. Secrets and variables (once)

GitHub: repo → **Settings** → **Secrets and variables** → **Actions**.

**Secrets** (New repository secret):

| Name | What to paste |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | The @TweetCoinAlertsBot token from BotFather. Required. |
| `TELEGRAM_CHAT_ID` | VIP channel id. Required for a live post. Previously `-1006049348166`. You can put this in **Variables** instead of Secrets. |
| `TWITTERAPI_IO_KEY` | TwitterAPI.io API key. Primary X/Twitter source. Never printed. If it is empty or the API returns 401/402/403/429, the scanner falls back automatically. |
| `X_BEARER_TOKEN` | Bearer token from the X developer portal. Used when TwitterAPI.io is unset or fails. Recent search is not included on a write-only free X app. |
| `X_API_KEY` and `X_API_SECRET` | Optional pair. Used only when `X_BEARER_TOKEN` is empty, to ask X for a bearer token. |

**Variables** (optional):

| Name | What it does |
| --- | --- |
| `DRY_RUN` | `1` prints the alert instead of sending it. |
| `AXIOM_REF_CODE` | Referral code on the Axiom **coin** button. Default `d2op`, so the button is `https://axiom.trade/t/{mint}?ref=d2op`. |
| `FOMO_REF_CODE` | Referral code on the Fomo **coin** button. Default `d2op`, so Solana is `https://fomo.family/tokens/solana/{mint}?ref=d2op`, BSC is `https://fomo.family/tokens/bnb/{ca}?ref=d2op`, Base is `https://fomo.family/tokens/base/{ca}?ref=d2op`, and Ink is `https://fomo.family/tokens/ink/{ca}?ref=d2op`. |
| `AXIOM_REF_LINK` | Caption line only (wins). Default `https://axiom.trade/@d2op`. Not the alert button. |
| `FOMO_REF_LINK` | Caption line only (wins). Default `https://fomo.family/r/d2op`. Not the alert button. |
| `PHANTOM_REFERRAL_URL` | Not used on the coin button. Phantom's token page has no referral parameter. |
| `PHANTOM_REFERRAL_ID` | Used only when the URL above is empty. Becomes `https://phantom.com/r/<id>`. |
| `PHANTOM_ICON_EMOJI_ID` | Optional custom-emoji id on the Phantom button. Leave empty and the button still works. |
| `AXIOM_ICON_EMOJI_ID` | Same for Axiom. |
| `FOMO_ICON_EMOJI_ID` | Same for Fomo. |
| `FOLLOW_LEVELS` | `1` tells VIP when a call hits the alert's +30% take-profit or -25% stop. Off if unset. |
| `DEX_FALLBACK` | `0` turns off the big DexScreener scan. On if unset. |
| `DEX_FALLBACK_EMPTY_SCANS` | Empty X scans in a row before that scan. Default 3. |
| `DEX_FALLBACK_CANDIDATES` | How many coins that scan may check. Default 250. |
| `DEX_CHAINS` | Comma-separated chains to scan. Default `solana,bsc,base,ink`. |
| `NON_CATALYST_MAX_MC` | Highest market cap for a coin with no tweet, retweet, or major catalyst. Default `100000`. Untweeted coins, including community takeovers, must also match the early-runner breakout profile. Tweeted, Elon/Trump, and verified-narrative coins can still alert up to the existing $1.5M cap. |
| `TWITTERAPI_PAGES` | TwitterAPI.io pages per query. Default 1. |
| `TWITTERAPI_LOOKBACK_MIN` | `since_time` window in minutes for paid search. Default 40. |
| `TWITTERAPI_ACCOUNT_EVERY` | Scans between key-account `last_tweets` calls. Default 3. |
| `TWITTERAPI_ACCOUNTS` | Comma-separated handles for `last_tweets`. Default `elonmusk`. |
| `TWITTERAPI_NARRATIVE_QUERIES` | Rotating narrative queries per scan when the paid key is set. Default 2. |
| `TWITTERAPI_WATCHER_SEC` | Seconds to reuse a paid Elon timeline in the watcher. Default 300. |

Bot tokens and the channel id are not written in the code. The Axiom, FOMO, and Phantom buttons have public default links, and the variables above replace them.

## 2. Turn it on / off
**Actions** tab → **scan** → **⋯** → **Enable workflow** / **Disable workflow**.

## 3. Run it right now
**Actions** tab → **scan** → **Run workflow** → **Run workflow**. Tap the run to see its log (what was checked and why coins were blocked).

On your own machine, with the same env vars exported:

```bash
pip install -r requirements.txt
DRY_RUN=1 python scanner.py
```

`DRY_RUN=1` prints the alert and does not call Telegram. Delete the `DRY_RUN` variable (or leave it unset) to go live.

## 4. Change the thresholds
Open `scanner.py` → pencil icon ✏️ → edit the numbers in the **THRESHOLDS** block at the top (market cap, liquidity, age, holder limits, how many posts per run) → **Commit changes**. The next run uses them.

## Free channel wins
Once a day at 23:00 UTC (5 PM Chicago), **wins** posts to the free channel @MemeCoinLoungeFree. It looks at VIP calls from the last 24 hours, checks the live market cap, and posts up to 3 coins that are up at least +50% (best first). Each post is a short video. Coins that are not up are skipped. If none qualify, it posts nothing. A coin is only recapped once (`recapped` in `state.json`).

It uses the same `TELEGRAM_BOT_TOKEN` secret and runs free on GitHub Actions. @TweetCoinAlertsBot must be an admin of @MemeCoinLoungeFree. A 400 or 403 on this job means it is not.

**Run it by hand:** **Actions** → **wins** → **Run workflow**. The first time, open **wins** → **⋯** → **Enable workflow** if no runs show up.

Every wins caption ends with `Join VIP 👑 https://t.me/+QFDj5yQOi14zOGI5` and `Trade the calls on Axiom: https://axiom.trade/@d2op or Fomo (10% off fees): https://fomo.family/r/d2op`. That join link is the only VIP invite.

## Paid group and free group
VIP (`TELEGRAM_CHAT_ID`) still gets every alert immediately. The free channel still gets the locked teaser, the 2x/3x/5x/10x reveal, the morning pulse, the win clips, and the weekly scoreboard. Those were already there. Teasers now say the chain, how long ago VIP got it, that safety passed, and a market-cap bucket. They still hide the name and the contract. Milestone posts in VIP say we called it, with the real percent and how long ago. Wording for new lines lives in `templates.py`.

Every run logs a `heartbeat: ok` line (or `heartbeat: FAIL` and a red job if the scanner crashes). A Telegram 400 or 403 says the bot is not an admin of that chat.

## SOL Early Trending
A separate free workflow, `sol-early`, polls `https://t.me/s/solearlytrending` about every 60 seconds in a loop of about 5h40m. Cron and the next-loop dispatch restart it. The main scan still reads the same page. Both share `state.json` and `sol_early_state.json`, so a coin already called is not posted twice. Each loop rebases and retries the state commit.

Each scan also reads the free public preview `https://t.me/s/solearlytrending` with plain HTTP. It does not use the Telegram API or a bot token. Only posts newer than the last seen id in `state.json` are parsed. Contract addresses are read from the post links first, including Soul scanner bot links, Soul Terminal, pump.fun, DexScreener, Birdeye, GMGN, Photon, and Axiom. On a recap, each ticker is tied to the CA on that same line. A name or ticker search is used only when the post has no CA link, and it is skipped when more than one coin shares that ticker or name. Only a fresh `🔥 … New Trending` post can lead to a call. `Top Early Trending` recaps, gain posts such as `is up 50%` or `2.1X`, and any other type are logged for the scorecard only. Any such gain post permanently blocks that contract from a later call. A New Trending coin is posted only if market cap is at most $60K, pair age is under 60 minutes, and it has not moved more than 2x since the channel post. A missing social link no longer blocks a coin that otherwise fits. Matched coins still go through the same safety checks as the other lanes. A coin that passes is posted in the normal alert format with the line `Source: SOL Early Trending`. Rejected coins are not posted. If t.me is unreachable, the scan skips this source and keeps going.

Every mentioned coin is logged, posted or not, with market cap at post time and later 1h/6h/24h marks from DexScreener. Claimed gains such as `2x` or `+300%` are marked verified or exaggerated against those numbers. The source scorecard tracks win rate (+50% peak within 24h), average peak multiple, rug rate, claim accuracy, and the share of posted coins that drop more than 20% from the post market cap within 15 minutes, for SOL Early Trending and the scanner's own lanes. After 20 resolved coins, a source is auto-distrusted if win rate is under 25%, rug rate is over 40%, or claim accuracy is under 50%. It turns back on if the numbers recover. Distrust never loosens a safety check.

## Terminal wallets
Each scan checks a rotating slice of the wallets in `sources/terminal_wallets.json` through free public Solana RPC. Add a name/wallet pair to `devs`, `traders`, or `big_kols` to track another wallet. A coin is flagged when a tracked dev launches a token, or when two or more different tracked traders or KOLs buy the same mint within 30 minutes. One wallet buying alone is not enough. Flagged coins go through the same safety checks as the other lanes. A coin that passes is posted in the normal alert format with `Source: Terminal wallets` and the wallet names that triggered it. If RPC is down, the scan skips this source and keeps going. These calls use the same source scorecard and auto-distrust rules as SOL Early Trending.

## Bundle sold-down exception
A bundled coin stays blocked unless the bundle wallets' live combined holding is under 20% of supply, top-10, dev, and insider checks are clean, the creator has no rug history, and every other safety block still passes. If the live holding cannot be measured, the coin stays blocked. These calls are tagged `bundle_sold`. After 10 resolved calls, the exception turns off if the win rate is under 25% or the rug rate is over 40%, and turns back on if those numbers recover.

## How the lanes fit
The scanner tries to catch the start of a real run at any size. Hard blocks are rug and safety signals, plus a coin that is already fading when it would post. Age, market-cap caps, and a missing tweet do not block a real runner.

The early lane and SOL Early Trending use the SLR fast-entry shape: about $25K to $60K, under 1 hour, and at least $15K liquidity. A social link is preferred and no longer required on its own. That shape is only for those early entries. SOL Early Trending still posts only from a fresh `🔥 … New Trending` post, and only while the coin is at most $60K, under 60 minutes old, and not already 2x from the channel post. Recap posts never trigger a call by themselves. If any watched Telegram group posts that a coin is up by any amount, including `up 1.5X`, `+50%`, `1x`, `up 80%`, `2x`, or `100% up`, that contract goes on a permanent `bragged_cas` blocklist and cannot post from any lane, Big Runner included. The scorecard and claim tracking still follow it. The gain check runs before any posting decision, including the sol-early fast path, so a brag seen in the same pass still blocks.

Any other clean coin can post through the runner path or the Big Runner lane when volume is surging versus its recent average, buys lead sells, price is breaking out or making higher lows, and it is not already up more than about 3x in 6 hours or dumping from its peak. Big Runner scales holder and liquidity minimums with market cap, so a $150K coin is not asked for 2,000 holders, while liquidity stays high enough to exit. Right before any Telegram coin post, the scanner re-checks fresh DexScreener momentum, waits about 35 seconds, and posts only if price and market cap are holding or rising.

## Extra free sources
`pump_graduating` watches pump.fun coins whose bonding curve is about 85% to 99% filled and whose 5m buys lead sells. Fill comes from the free pump.fun live list when reserves are present, otherwise from public Solana RPC curve math. `fresh_migration` watches pump.fun coins whose PumpSwap or Raydium pair is under 15 minutes old and still seeing buyers flood in. If GeckoTerminal is rate-limited, the same check uses DexScreener's free PumpSwap search. `gecko_trending` adds GeckoTerminal trending and new Solana pools, within the free rate limit, and those calls are tagged `gecko_trending` on the scorecard. Five more public call channels are read from their `t.me/s` previews, listed in `sources/telegram_channels.json`: [SOL Early](https://t.me/s/sol_early), [SpyDefi](https://t.me/s/spydefi), [MadApes Gambles](https://t.me/s/mad_apes_gambles), [SmugCalls](https://t.me/s/SmugCalls), and [MALPA Early Calls](https://t.me/s/malpa_call). Those channels use the same CA-first link parsing as SOL Early Trending. Recap and brag posts go to the scorecard only. Each source has its own scorecard row and auto-distrust. A source outage is skipped quietly.

## Free X watch
Official X search and TwitterAPI.io stay off. Each scan instead polls a rotating batch of up to 60 accounts in `sources/x_watch_accounts.json` through the free fxtwitter timeline `https://api.fxtwitter.com/2/profile/<handle>/statuses`. If that timeline fails, the scan retries with `with_replies=1`. The full list of about 445 accounts is covered about every 40 minutes. Those timelines work best for a few minutes after each quarter hour and often fail in between, so a failed read is retried on a later rotation. No login and no key. A tweet can name a Solana contract, a pump.fun or DexScreener link, or a `$TICKER`. Ticker-only matches use the same exact-match, no-competing-coin rule as the Telegram sources. A found coin is tagged `x_watch:<handle>` with the tweet URL and time, so tweeted-coin rules apply. It still faces every safety check, the lane logic, the momentum gate, and the `bragged_cas` block. Each handle has its own scorecard row and auto-distrust. A failed account read is skipped quietly.

## Dex paid
A paid DexScreener profile or boost, read from the free `orders/v1` endpoint, only raises a coin's score. It never posts a coin by itself and never skips a safety, lane, or momentum check.

## DexScreener fallback
X runs every time. If three X runs in a row post nothing, the next run checks up to 250 coins from DexScreener on the chains in `DEX_CHAINS` (default Solana, BSC, Base, and Ink), with its own filter block at the top of `scanner.py` (`DEX_*` and `EXAMPLE_COINS`). Safety checks are still required. Solana coins go through RugCheck. BSC and Base coins go through GoPlus Security's free public API and are blocked if that check cannot be completed. Ink coins go through GeckoTerminal token info (GoPlus does not support chain id 57073) and are blocked if that check cannot be completed, if `gt_score` is missing or under 40, if the token is marked a honeypot, or if the pair has fewer than 10 sells in the last hour. EVM coins also need at least $20,000 liquidity. Robinhood is not scanned. At most one coin is posted, and only if it passes. The score mixes "looks like the example coins when they were early" with the usual strength score, so a strong coin that is not a close match can still win. The streak is saved in `state.json` and resets after that scan, or when X posts a coin.

## Buttons on a VIP alert
Each alert is a photo. If DexScreener has a coin logo, that is the picture. If not, it is a banner. Either way, the Phantom, Axiom, and Fomo icons from those apps' own sites sit in a strip along the bottom, in the same order as the first three buttons. The files are in `assets/logos/`.

VIP buttons open the coin, not a profile page:

1. **FOMO** (`https://fomo.family/tokens/solana/{mint}?ref=d2op`) and **Phantom** (`https://phantom.com/tokens/solana/{mint}`)
2. **Axiom** (`https://axiom.trade/t/{mint}?ref=d2op`)
3. **💊 Buy on Pump.fun** on its own row (`https://pump.fun/coin/{mint}`)
4. **📊 Chart** and **🛡️ RugCheck**
5. **↗ Source** only when the coin came from an X post

Fomo keeps `ref=d2op` on the token URL (the page passes that address to the app). Axiom's button uses the per-token path with `?ref=d2op`. Phantom's token page does not accept a referral, so that button is the plain coin link. pump.fun has no referral on the coin URL.

**📤 Share** stays on free-channel posts only (teasers, reveals, and win clips). VIP alerts do not have Share. The long "BUY HERE" labels are still on the free-channel keyboard.

The three buy labels are in `templates.py`. Each buy button is sent with Telegram's green `success` style. If Telegram answers 400, that message is sent again without the color. Style works for any bot, including in a channel. It does not need Premium. A custom emoji on the button still needs the emoji id and the Fragment or Premium rules above.

If the coin was found in an X post, a short **↗ Source** row is added. The old Buy button opened Jupiter at `https://jup.ag/swap/SOL-{contract}`. That link is gone.

The contract address is in a monospace line you can tap to copy. The last line stays `Not financial advice, DYOR.`

### Logos on the button itself
Telegram can show a custom emoji before a button label. The field is `icon_custom_emoji_id` (Bot API 9.4, February 2026). It is optional. Leave `PHANTOM_ICON_EMOJI_ID`, `AXIOM_ICON_EMOJI_ID`, and `FOMO_ICON_EMOJI_ID` empty and the buttons still send. If Telegram rejects an id, that alert is sent again without the icons.

How to get an id:

1. You need a custom emoji. Uploading one takes Telegram Premium, or a custom emoji pack you already have.
2. Send that emoji to [@RawDataBot](https://t.me/RawDataBot), or to any chat where you can read the message data.
3. Find the entity with type `custom_emoji` and copy `custom_emoji_id`. It is a number. Put it in the matching Actions variable (Settings → Secrets and variables → Actions → Variables).

Where it actually appears: Telegram allows the icon only if the bot bought extra usernames on Fragment, **or** the bot owner has Premium and the message is a private chat, a group, or a supergroup. These alerts go to a **channel**. Premium alone does not cover a channel post, so the icon will not show there unless the bot has those Fragment usernames. The logo strip on the photo does not need any of that. Older Telegram apps show the label and skip the icon.

## Milestones, dumps, teasers
On each scan, VIP calls from the last 72 hours are checked again. A coin is posted once at 2x and once at 3x (`🚀 $SYMBOL just hit 2x from our call ($48K → $96K)`), using the market cap that was actually read. If it falls 50% from a high that was above the call, VIP gets one dump warning.

The free channel gets a locked teaser when a new VIP call is posted (`🔒 VIP just got a new call...`), with no coin name or address, at most 6 a day, plus the Join VIP link. When that call hits 2x, the free channel is told the symbol and the market caps once, with a Chart button.

## Morning pulse
Every day at 14:00 UTC (8 AM Chicago) **morning** posts to @MemeCoinLoungeFree: SOL and BTC prices, the Fear & Greed index, and up to 5 Solana coins from DexScreener's most-boosted list (name, market cap, 24h change). DexScreener does not publish its trending rank, so that list is the most-boosted coins, not a rank we made up. Any section whose API fails is left out. If every section fails, it posts nothing. The message ends with `Trending, not calls. NFA.` and the Join VIP link.

**Run it by hand:** **Actions** → **morning** → **Run workflow**.

## Scoreboard
**scoreboard** posts Sunday at 00:00 UTC (Saturday 6 PM Chicago) for the past 7 days, and at 00:00 UTC on the 1st for the month that just ended. VIP gets the call count, the share that hit 2x (only calls with a measured market cap), the best call, and the worst call. The free channel gets the top 3 wins only, plus the Join VIP link. If there were no calls, it posts nothing.

**Run it by hand:** **Actions** → **scoreboard** → **Run workflow** → pick **weekly** or **monthly**.

## Welcome pin
**pin-welcome** does not run on a timer. **Actions** → **pin-welcome** → **Run workflow** sends one welcome message in the free channel and one in VIP, then pins each (silent pin). The bot has to be an admin with permission to pin. Run it once.

## In Telegram itself
The code cannot set the channel photo, the description, or which message stays pinned. Do those in the Telegram app: channel photo, description, and a pinned welcome (or run **Actions** → **pin-welcome** once). The bot has to be an admin that is allowed to post.

## Notes
- `state.json` remembers which coins were already posted (it never re-posts one) and caches recent checks. The workflow commits it after each run. Don't edit it, but you can reset it by replacing its contents with `{"alerted": {}, "checked": {}}`.
- Many runs post nothing. That is the filter doing its job; the log says why each coin was blocked.
- It is automated and has no human judgment on tweets or story. It only checks numbers and holder safety. Not financial advice.
- `TWITTERAPI_IO_KEY` turns on paid X search. Without it the log warns and falls back. `X_BEARER_TOKEN` is the next X path. Without either, the log says `X scan skipped` and the DexScreener / GeckoTerminal lists are still checked.
- Each run prints `heartbeat: ok` with how many coins were checked. A crash prints `heartbeat: FAIL` and fails the job.

## Holder hard block (every lane)

A coin is rejected when any of these is true. Missing numbers are a reject, not a pass.

| Check | Block when |
| --- | --- |
| One non-pool wallet | more than 5% of supply |
| Top 10 non-pool wallets | more than 25% |
| Dev / creator | more than 5%. The original scanner still uses 3%, which is stricter, so that lane is unchanged on this row |
| Insider networks | more than 10% |
| RugCheck | rugged, mint or freeze authority on, danger risk, copycat, LP not locked on a non-PumpSwap pool |
| Bundle | the existing same-balance check, and the existing distributed-bundle check (many top wallets in a narrow band under 1%) |

Pool, pump.fun bonding-curve, burn, and known program accounts are not counted as wallets. RugCheck `topHolders` is the source that answers. Solana `getTokenLargestAccounts` on the public mainnet RPC is the fallback when RugCheck has no holder list. That RPC often returns 429 from a datacenter, and then the coin is rejected.

The original market-cap, liquidity, age, buy/sell, and volume gates in the `THRESHOLDS` block of `scanner.py` are unchanged aside from the single-wallet cap moving from 8% to 5%.

## Config file

New-lane numbers live in `config.json` at the repo root. Edit a number, commit, and the next scan uses it. Do not lower `phantom.liq_min_dex` or `phantom.liq_min_social` to force a post. The code also refuses to raise the holder caps above 5% / 25% / 5% / 10%.

| Key | Default | What it does |
| --- | --- | --- |
| `phantom.liq_min_dex` | 150000 | Minimum liquidity for a DexScreener fallback coin. No X link required |
| `phantom.liq_min_social` | 100000 | Minimum liquidity when the token has an X/Twitter link plus a site or Telegram |
| `phantom.buy_sell_ratio` | 1.2 | Buys must be at least this many times sells on m5, h1, and h6 |
| `phantom.spike_cap_m5` | 25 | Skip when the 5-minute move is above this percent |
| `phantom.spike_cap_m15` | 40 | Skip when the 15-minute move is above this percent |
| `phantom.near_high_max_drop` | 15 | Skip when price is at least this far under a recent window |
| `phantom.buy_accel_ratio` | 1.05 | m5 buy rate must beat the h1 buy rate by this factor |
| `phantom.min_unique_buyers` | 20 | GeckoTerminal unique buyers required on a finalist |
| `phantom.stale_minutes` | 5 | Newest Gecko trade older than this is rejected |
| `phantom.candidate_cap` | 1000 | Stop gathering once this many unique mints are in hand |
| `paper.size_usd` | 10 | Paper position size. Not a live order |
| `paper.stop_loss_pct` | 15 | Full exit. There is no take-profit |
| `paper.round_hours` | 24 | Close the paper position at the end of the round |
| `early.mc_min` / `early.mc_max` | 5000 / 120000 | Market-cap window for the early lane |
| `early.age_min_minutes` | 2 | Younger than this is skipped |
| `early.max_posts_per_day` | 6 | Raise this in the file if you would rather see more early posts |
| `early.require_socials` | true | A twitter, telegram, or website link is required |
| `logs.keep` | 300 | Decision-log rows kept |

`paper.live_execution` must stay `false`. If it is ever set true, the phantom lane posts nothing and does not trade.

## PHANTOM SIGNAL (the 1K fallback)

Runs in the same scan job, after the tweet lane and the existing DexScreener fallback both post nothing. It does not replace those filters.

It pulls Solana mints from DexScreener token-profiles, token-boosts (latest and top), latest pair search, and GeckoTerminal trending and new pools, then dedupes by mint. The cap is 1000. A live pull on 15 Dec 2026 from a cloud runner got **252 to 264 unique mints** (about 250 had pair data). GeckoTerminal `new_pools` often returns HTTP 429. Profiles and boosts are about 30 rows each, and each search is about 30 pairs, with a lot of overlap. The lane does not invent extra coins and does not lower a floor to fill the list.

Two ways to qualify. A coin can be both.

- **Carrier Pigeon** (buying pressure): liquidity at least $150K. No X link required. Confirmation needs all of these, using DexScreener **transaction counts** because DexScreener does not publish a buy/sell USD split: buys at least 1.2× sells on m5, h1, and h6; h1 volume above the h6 hourly average; the m5 buy rate faster than the h1 buy rate; unique buyers from GeckoTerminal; price not more than about 15% under the recent windows; no 5m or 15m spike; sells not accelerating. Finalists without a Gecko trade timestamp, a 15m change, or unique buyers are rejected.
- **Quiet Librarian** (social): liquidity at least $100K, an X/Twitter link, and a website or Telegram link. The same pressure rules apply. DexScreener does not report follower counts, so "meaningful social" here is the link plus a second profile link, not a measured audience.

Qualified coins are scored on liquidity, socials, buy pressure, sell pressure, volume level, volume consistency, price action, and freshness. The highest score is posted, at most one per run, tagged `🧠 PHANTOM SIGNAL`, with one entry line. Ties break on buy ratio, then liquidity, then the mint. If none qualify, the log says `NO QUALIFIED OPPORTUNITIES` and nothing is posted.

The same run keeps one **PAPER** position at a time (default $10). No second entry, no partial sell, no fixed take-profit. It exits the full size on a 15% stop, on seller takeover (sells lead on m5 and h1 and volume is falling, or the entry signals die), or when the round ends (default 24h). Stats are labeled `PAPER` in `logs/stats.json`. Nothing in this repo sends a swap.

## Early lane

Separate from the phantom lane. It looks for pump.fun / PumpSwap coins from about $8K to $120K market cap (the move Devon watches toward about $100K). It runs every scan, posts at most one, and at most 6 a day unless you raise `early.max_posts_per_day`. The tag is `⚡ EARLY — small size, high risk`.

It needs age of at least 3 minutes, market cap rising across the last two checks, fast buys (m5 buys clearly ahead of sells, or unique buyers / txns rising), a social link, the holder hard block, and a real bonding-curve fill. PumpSwap pairs are treated as graduated (fill known). A pump.fun coin still on the curve needs reserves from the `currently-live` list, or it is rejected.

What the free sources actually returned: DexScreener search for `pumpfun` / `pumpswap`, GeckoTerminal `new_pools`, and `https://frontend-api-v3.pump.fun/coins/currently-live` (this one responded). One pull saw 83 early candidates and 12 inside the $8K–$60K band. These did not work from this runner: `frontend-api.pump.fun` (Cloudflare 530), `advanced-api-v2.pump.fun` (530), and `GET /coins/{mint}` on frontend-api-v3 (404). Dev sells are blocked only when a trade list already names the creator. That list is usually absent, and the card shows `—` instead of a made-up "no sells".

The daily cap is the piece that can hide a later runner. Holder checks stay strict either way. Raise the cap in `config.json` if you want more of them.

## Logs and stats

`logs/decisions.json` and `logs/decisions.csv` store every candidate pass/fail the lanes write down, trimmed to `logs.keep` rows. `logs/stats.json` has win rate and average return for the tweet lane, the phantom lane, the early lane, and the elon/trump tag, plus the PAPER account split by Carrier Pigeon, Quiet Librarian, and combined. A call is tagged elon/trump when the name, symbol, or tweet text matches the keywords in `config.json`. Those words are also in the phantom search list. There is no separate order sender for that tag. Returns use a market cap that was actually stored. A missing average stays blank.

The scan job commits `state.json` and those log files together, on the existing `scanner-loop-v2` concurrency group.

## Alert card

Every VIP lane uses `alertcard.build_card`. The photo is the DexScreener image via `sendPhoto` when the caption fits in 1024 characters. Otherwise it is a `sendMessage`. Missing stats are `—`.

Buttons: **FOMO**, **Phantom**, **Axiom**, then **💊 Buy on Pump.fun** on its own row (`https://pump.fun/coin/{ca}`), then Chart and RugCheck. Every card keeps `Hold: about 15–30 minutes` and `Long term: NN% confident`. A tweet-triggered alert adds `𝕏 by @handle`, likes / reposts / views when X returned them, and a `fxtwitter.com` link. `link_preview_options` points at that link on the text fallback. Telegram does not expand a link preview inside a photo caption, so the preview shows on the text message when there is no image.

A fake-data render is in `docs/alert-preview.html`. It does not call Telegram.

The card uses six sections: Coin Info, Market Stats, Safety Check, Tweet, Why It Was Created, and Contract. Coin Info shows the chain as `SOL`, `BSC`, `BASE`, or `INK`. An untweeted runner alert is labeled `🔥 Best Coin of the Hour (Not Tweeted)` at the top and in Coin Info, and the Tweet section says `Not tweeted — best coin of the hour`. Tweeted and catalyst alerts keep the normal tweet display. It does not recommend buying. It still includes the hold time in minutes and `Long term: NN% confident` (or `Long term: —` when that figure was not computed). If the origin is not verified, Why It Was Created says `Unknown`. Solana alerts keep the FOMO, Phantom, Axiom, and Pump.fun buttons. BSC and Base alerts use the same FOMO, Phantom, and Axiom buy rows, pointed at that coin: Fomo `https://fomo.family/tokens/bnb/{ca}?ref=d2op` or `https://fomo.family/tokens/base/{ca}?ref=d2op`, Phantom `https://phantom.com/tokens/bnb/{ca}` or `https://phantom.com/tokens/base/{ca}`, Axiom with `ref=d2op`. BSC then adds PancakeSwap, Base adds Uniswap, and both keep Chart, GoPlus, and GMGN. Ink alerts use FOMO `https://fomo.family/tokens/ink/{ca}?ref=d2op`, Phantom `https://phantom.com/tokens/ink/{ca}`, Axiom with `ref=d2op`, Uniswap `https://app.uniswap.org/swap?outputCurrency={ca}&chain=ink`, Chart on DexScreener, and Explorer `https://explorer.inkonchain.com/token/{ca}`. Ink Safety Check shows `GeckoTerminal pass` and notes when holder breakdown isn't reported. Pump.fun is not shown on `0x` contracts.

## Troubleshooting
- **Red X on a run:** tap the run, then the **scan** job, and read the last lines.
  - A `TELEGRAM_BOT_TOKEN`-missing message means re-add the secret with that exact name.
  - A `TELEGRAM_CHAT_ID`-missing message means add that variable or secret. The id that used to be in the code is `-1006049348166`.
  - A Telegram **401** means the bot token is wrong, so copy it again from BotFather.
  - A Telegram **400** or **403** means re-add @TweetCoinAlertsBot as admin of the VIP channel.
  - `TwitterAPI.io skipped` or `TwitterAPI.io unavailable` means the paid key is missing or the API refused the call. The scan then uses the free/fallback X path. The key itself is never printed.
  - `X scan skipped` means neither `TWITTERAPI_IO_KEY` nor `X_BEARER_TOKEN` produced posts. `X search failed` with HTTP 401 or 403 means the X token is wrong, or the X app plan cannot use recent search.
- **Green runs with no posts** are normal. The filter blocked every coin; the log says why.
- **No runs showing up:** run it by hand (**Actions** → **scan** → **Run workflow**) or tap **Enable workflow**. Scheduled runs can sit out for a while after the workflow file changes; a manual run still works.
- **Reset state:** replace `state.json` with `{"alerted": {}, "checked": {}}`.
- **Editing a threshold:** change only the number. Never change the name or the `#` note. If an edit breaks the file, open the file history and restore the last good version.

## Elon/Trump watcher

No AI. **watcher** (`.github/workflows/watcher.yml`) runs every 5 minutes on `main`. Each run checks about once a minute for about 4.5 minutes, then stops. A concurrency group keeps two runs from stacking. It uses the same `TELEGRAM_BOT_TOKEN` secret. The VIP chat is `TELEGRAM_CHAT_ID` when that is set, otherwise `-1006049348166`. Elon reads use `TWITTERAPI_IO_KEY` when that secret works, and fall back to fxtwitter if the key is missing or the paid API fails. Trump stays on the free RSS feed.

It reads two public sources:

- Elon Musk on X, from TwitterAPI.io `last_tweets` when `TWITTERAPI_IO_KEY` works, otherwise `https://api.fxtwitter.com/2/profile/elonmusk/statuses`. fxtwitter is undocumented and sometimes returns HTTP 500. Those responses are retried. Paid Elon reads are reused for about 5 minutes so the watcher's 60-second loop does not spend credits on every pass.
- Donald Trump on Truth Social, from the RSS feed `https://www.trumpstruth.org/feed?limit=10`. Truth Social itself is behind Cloudflare, and his X account is stale, so neither of those is used.

The first successful read of a source only stores the current post ids in `watcher/state.json`. It does not alert. After that:

1. A new post whose text matches a fixed crypto word list is posted once to VIP, even when no coin is found. Matching is case-insensitive and uses word boundaries, so "sol" does not match "solar" and "sec" does not match "secret". Any `$TICKER` counts. The message is tagged `🚨 ELON/TRUMP CRYPTO POST` and includes who posted, the text, the time, the link (x.com or truthsocial), and an image when the post has one. The same post id is not sent twice.
2. `$TICKERS`, hashtags, quoted phrases, and capitalized words (minus ordinary stopwords) are searched on DexScreener for a Solana pair created after the post, or up to about 10 minutes before it. Reposts and quote posts count, and the quoted text is included. The search keeps going until 60 minutes after the post.
3. A pair has to clear the same hard safety blocks as the scanner (`holders.py` plus RugCheck): one non-pool wallet at most 5%, top 10 at most 25%, dev at most 5%, insiders at most 10%, rug and bundle flags, and the evenly spread holder pattern. Holder percents come from RugCheck. When RugCheck has no holder list, the watcher calls Solana `getTokenLargestAccounts`. Missing numbers reject the coin. Liquidity must be at least $8,000, and buys must lead sells on both the 5-minute and 1-hour windows. At most one coin is posted per post, on the same radar card as the other lanes, tagged `🗣️ ELON/TRUMP POST PLAY — small size, high risk`. A contract already alerted by the watcher or by the scanner's `state.json` is not posted again.

`watcher/state.json` is committed back after a run the same way `state.json` is. A blip on a source is logged and retried. If a source fails every attempt for the whole run, or the script throws, the job fails on purpose.

Limits: fxtwitter is undocumented. trumpstruth can lag the original post by a few minutes. Image-only posts are missed, because there is no OCR. GitHub's cron can start late or skip a run. The public Solana RPC often refuses `getTokenLargestAccounts`. A coin RugCheck already has holder numbers for can still pass. A coin with no holder numbers at all is skipped.

On your machine:

```bash
pip install -r requirements.txt
python watcher/watch.py --dry-run
```

`--dry-run` reads the live sources once, prints what it would send, and does not call Telegram or write state. A real first run only seeds ids.
