# Meme Coin Auto Scanner

Scans new Solana coins every 5 minutes (no AI, free) and posts the ones that pass the safety checks to your Telegram channel as "🤖 Auto Scan". Runs on GitHub Actions, so it keeps working when Grok Bot credit runs out.

**Make this repo public.** Public repos get unlimited free Actions minutes. A private repo's free monthly minutes won't cover a run every 5 minutes. Your bot token stays safe either way, because it lives in a secret and is never in the code.

GitHub may start scheduled runs a few minutes late, or skip one now and then. That is normal. If the repo has no activity for 60 days GitHub pauses the schedule (the state commits usually keep it alive; if it ever pauses, tap "Enable workflow").

## 1. Add the bot token (once)
GitHub app: open the repo → ⋯ / **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
(Mobile browser works too; if the app hides Settings, use github.com in "Desktop site" mode.)
- Name: `TELEGRAM_BOT_TOKEN`
- Secret: your @TweetCoinAlertsBot token from BotFather

Optional (same screen, **Variables** tab): `TELEGRAM_CHAT_ID` to post somewhere else. Default is the VIP channel `-1006049348166`. The bot must be an admin of that channel.

## 2. Turn it on / off
**Actions** tab → **scan** → **⋯** → **Enable workflow** / **Disable workflow**.

## 3. Run it right now
**Actions** tab → **scan** → **Run workflow** → **Run workflow**. Tap the run to see its log (what was checked and why coins were blocked).

To test without posting: add a repo variable `DRY_RUN` = `1` (Settings → Secrets and variables → Actions → Variables). The log then prints the alert instead of sending it. Delete the variable to go live.

## 4. Change the thresholds
Open `scanner.py` → pencil icon ✏️ → edit the numbers in the **THRESHOLDS** block at the top (market cap, liquidity, age, holder limits, how many posts per run) → **Commit changes**. The next run uses them.

## Free channel wins
Once a day at 23:00 UTC (5 PM Chicago), **wins** posts to the free channel @MemeCoinLoungeFree. It looks at VIP calls from the last 24 hours, checks the live market cap, and posts up to 3 coins that are up at least +50% (best first). Each post is a short video. Coins that are not up are skipped. If none qualify, it posts nothing. A coin is only recapped once (`recapped` in `state.json`).

It uses the same `TELEGRAM_BOT_TOKEN` secret and runs free on GitHub Actions. @TweetCoinAlertsBot must be an admin of @MemeCoinLoungeFree. A 400 or 403 on this job means it is not.

**Run it by hand:** **Actions** → **wins** → **Run workflow**. The first time, open **wins** → **⋯** → **Enable workflow** if no runs show up.

Every wins caption ends with `Join VIP 👑 https://t.me/+QFDj5yQOi14zOGI5` and `Trade the calls on Axiom: https://axiom.trade/@d2op or Fomo (10% off fees): https://fomo.family/r/d2op`. That join link is the only VIP invite.

## Buttons on a VIP alert
Each VIP alert has buttons, in rows of 2 or 3: **Chart** (DexScreener), **Buy**, **RugCheck**, **🎁 Trade on Axiom** (`https://axiom.trade/@d2op`), and **📱 Trade on Fomo (10% off fees)** (`https://fomo.family/r/d2op`).

Buy opens `https://jup.ag/swap/SOL-{ca}` unless you set a repo variable `BUY_LINK_TEMPLATE` with `{ca}` in it (Settings → Secrets and variables → Actions → Variables). Leave that variable unset to keep Jupiter.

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

## Notes
- `state.json` remembers which coins were already posted (it never re-posts one) and caches recent checks. The workflow commits it after each run. Don't edit it, but you can reset it by replacing its contents with `{"alerted": {}, "checked": {}}`.
- Many runs post nothing. That is the filter doing its job; the log says why each coin was blocked.
- It is automated and has no human judgment on tweets or story. It only checks numbers and holder safety. Not financial advice.
- `X_BEARER_TOKEN` is an optional secret for a future X (Twitter) source. See `x_hook()` in `scanner.py`. Unused for now.

## Troubleshooting
- **Red X on a run:** tap the run, then the **scan** job, and read the last lines.
  - A `TELEGRAM_BOT_TOKEN`-missing message means re-add the secret with that exact name.
  - A **401** means the token is wrong, so copy it again from BotFather.
  - A **400** or **403** means re-add @TweetCoinAlertsBot as admin of the VIP channel.
- **Green runs with no posts** are normal. The filter blocked every coin; the log says why.
- **No runs showing up:** run it by hand (**Actions** → **scan** → **Run workflow**) or tap **Enable workflow**. Scheduled runs can sit out for a while after the workflow file changes; a manual run still works.
- **Reset state:** replace `state.json` with `{"alerted": {}, "checked": {}}`.
- **Editing a threshold:** change only the number. Never change the name or the `#` note. If an edit breaks the file, open the file history and restore the last good version.
