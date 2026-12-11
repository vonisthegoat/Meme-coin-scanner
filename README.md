# Meme Coin Auto Scanner

Every 5 minutes this reads recent X posts for Solana meme-coin contract addresses, checks the same safety filters as before (market cap, liquidity, age, buys, RugCheck), and posts a coin that passes to your Telegram channel. It also still watches DexScreener and GeckoTerminal so a quiet stretch on X does not leave the scanner blind. No AI. Runs on GitHub Actions, so your computer can be off.

**Make this repo public.** Public repos get unlimited free Actions minutes. A private repo's free monthly minutes won't cover a run every 5 minutes. Tokens stay in GitHub secrets, not in the code.

GitHub may start the 5-minute job a few minutes late, or skip one now and then. That is normal for Actions cron. If the repo has no activity for 60 days GitHub pauses the schedule (the state commits usually keep it alive; if it ever pauses, open **Actions** → **scan** → **Enable workflow**).

## Will it run by itself after this is merged?

Yes, once the pull request is merged into `main`, as long as the **scan** workflow is enabled. You do not need a computer on. The schedule does not run on the pull request itself. Only `main` is on the timer.

It will not post, and the job will fail on purpose, until both of these are set:

1. Secret `TELEGRAM_BOT_TOKEN` (this repo already has one if alerts have been going out).
2. Variable or secret `TELEGRAM_CHAT_ID`. The channel id that used to be written in the code is `-1006049348166`. Put that value in the variable if that is still the VIP channel. The bot must be an admin there.

X search stays off until you add secret `X_BEARER_TOKEN`. The rest of the scan still runs. If a repo variable `DRY_RUN` is `1`, it prints alerts and does not send them. Leave that variable unset (or delete it) to post for real.

After the merge, open **Actions** → **scan**. If nothing starts within about 15 minutes, click **Enable workflow**, then **Run workflow** once. Later runs are the 5-minute timer.

## 1. Secrets and variables (once)

GitHub: repo → **Settings** → **Secrets and variables** → **Actions**.

**Secrets** (New repository secret):

| Name | What to paste |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | The @TweetCoinAlertsBot token from BotFather. Required. |
| `TELEGRAM_CHAT_ID` | VIP channel id. Required for a live post. Previously `-1006049348166`. You can put this in **Variables** instead of Secrets. |
| `X_BEARER_TOKEN` | Bearer token from the X developer portal. Required to read posts. Recent search is not included on a write-only free X app. |
| `X_API_KEY` and `X_API_SECRET` | Optional pair. Used only when `X_BEARER_TOKEN` is empty, to ask X for a bearer token. |

**Variables** (optional):

| Name | What it does |
| --- | --- |
| `DRY_RUN` | `1` prints the alert instead of sending it. |
| `AXIOM_REF_LINK` | Overrides the Axiom button. Default `https://axiom.trade/@d2op`. |
| `FOMO_REF_LINK` | Overrides the FOMO button. Default `https://fomo.family/r/d2op`. |
| `PHANTOM_REFERRAL_URL` | Overrides the Phantom button. Default `https://phantom.com/r/devtrades09`. |
| `PHANTOM_REFERRAL_ID` | Used only when the URL above is empty. Becomes `https://phantom.com/r/<id>`. |
| `HEARTBEAT` | `1` posts the only "scanner is live" ping, including how many coins that run checked. Off if unset. |
| `HEARTBEAT_MINUTES` | Gap between pings. Default 360. Minimum 5. Set `60` for about hourly. |
| `REPLY_START` | `1` answers a private `/start` to the bot. Off if unset. |
| `TELEGRAM_PAID_CHAT_ID` | Paid group. If empty, `TELEGRAM_CHAT_ID` is the paid group. |
| `TELEGRAM_FREE_CHAT_ID` | Free group. Default `@MemeCoinLoungeFree`. |
| `PAID_JOIN_URL` | Join Paid button. Default is the VIP invite already in the repo. |
| `FREE_ALERT_EVERY` | Share every Nth paid alert with the free group. Default 3. `0` turns it off. |
| `FREE_ALERT_DELAY_MINUTES` | How long the free copy waits. Default 15. The queue is in `state.json`. |
| `DAILY_RECAP` | `1` posts today's calls, up and down, to both groups. Off if unset. |
| `DAILY_RECAP_HOUR` | UTC hour to send that recap. Default 23. |
| `POLL` | `1` sends an occasional poll in the paid group. Off if unset. |
| `DEX_FALLBACK` | `0` turns off the big DexScreener scan. On if unset. |
| `DEX_FALLBACK_EMPTY_SCANS` | Empty X scans in a row before that scan. Default 3. |
| `DEX_FALLBACK_CANDIDATES` | How many coins that scan may check. Default 1000. |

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
The paid group (`TELEGRAM_CHAT_ID` or `TELEGRAM_PAID_CHAT_ID`) gets every alert as soon as it passes. The free group gets every 3rd one (change with `FREE_ALERT_EVERY`) about 15 minutes later. The wait is stored in `state.json`, so it still happens when each run is a fresh GitHub Actions job. The free copy says how many minutes ago paid members got it, and adds a Join Paid button.

Locked teasers, the daily win clips, and the weekly scoreboard were already there. They are unchanged. `DAILY_RECAP=1` is separate: once a day it lists that day's calls in both groups, including the ones that went down. If a live market cap is missing, that row says "not measured".

`HEARTBEAT=1` is the status post (coins checked, not a coin call). It stays off until you set it. `POLL=1` is an occasional paid-group poll and also stays off.

## DexScreener fallback
X runs every time. If three X runs in a row post nothing, the next run checks up to 1000 Solana and Robinhood coins from DexScreener, with its own filter block at the top of `scanner.py` (`DEX_*` and `EXAMPLE_COINS`). Rug checks are still required. Solana coins go through RugCheck. Robinhood is included in the search, but RugCheck does not cover that chain, so those coins are not posted. At most one coin is posted, and only if it passes. The score mixes "looks like the example coins when they were early" with the usual strength score, so a strong coin that is not a close match can still win. The streak is saved in `state.json` and resets after that scan, or when X posts a coin.

## Buttons on a VIP alert
Each alert is a photo (the coin logo, or a Meme Coin Lounge banner when DexScreener has no logo) with a short caption. Buttons:

1. **👻 Buy on Phantom**, its own row. Default `https://phantom.com/r/devtrades09` (or `PHANTOM_REFERRAL_URL`). Phantom does not document a way to attach that referral to one token, so the button uses the referral link as-is.
2. **⚡ Trade on Axiom**, its own row (`https://axiom.trade/@d2op`)
3. **🚀 Trade on FOMO**, its own row (`https://fomo.family/r/d2op`)
4. **📊 Chart** and **🛡️ RugCheck** together on one short row

If the coin was found in an X post, a short **↗ Source** row is added. The old Buy button opened Jupiter at `https://jup.ag/swap/SOL-{contract}`. That link is gone.

The contract address is in a monospace line you can tap to copy. The last line stays `Not financial advice, DYOR.`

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
- `X_BEARER_TOKEN` turns on the X search. Without it the log says `X scan skipped` and the DexScreener / GeckoTerminal lists are still checked.
- `HEARTBEAT=1` is the only switch for the "scanner is live" ping. `REPLY_START=1` is the only switch for a private `/start` reply. Both are off unless you set them.

## Troubleshooting
- **Red X on a run:** tap the run, then the **scan** job, and read the last lines.
  - A `TELEGRAM_BOT_TOKEN`-missing message means re-add the secret with that exact name.
  - A `TELEGRAM_CHAT_ID`-missing message means add that variable or secret. The id that used to be in the code is `-1006049348166`.
  - A Telegram **401** means the bot token is wrong, so copy it again from BotFather.
  - A Telegram **400** or **403** means re-add @TweetCoinAlertsBot as admin of the VIP channel.
  - `X scan skipped` means `X_BEARER_TOKEN` is not set. `X search failed` with HTTP 401 or 403 means the token is wrong, or the X app plan cannot use recent search.
- **Green runs with no posts** are normal. The filter blocked every coin; the log says why.
- **No runs showing up:** run it by hand (**Actions** → **scan** → **Run workflow**) or tap **Enable workflow**. Scheduled runs can sit out for a while after the workflow file changes; a manual run still works.
- **Reset state:** replace `state.json` with `{"alerted": {}, "checked": {}}`.
- **Editing a threshold:** change only the number. Never change the name or the `#` note. If an edit breaks the file, open the file history and restore the last good version.
