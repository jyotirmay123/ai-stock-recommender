# Session trading pilot

A single-user, long-only intraday paper trading desk for ordinary Apple shares. The worker watches a real-time IEX bid/ask feed through Alpaca. It places and fills simulated fractional-share orders in a private EUR ledger. The dashboard shows cash, positions, recent orders, daily and weekly net trading P&L, worst session, peak-to-trough loss and the share of complete sessions with a positive result.

**Execution boundary.** Trading 212's API Terms §4.2(a) prohibit algorithmic trading. Section 11 explicitly includes software deciding order timing, price or quantity. This pilot uses independent data and simulated execution. It does not connect to Trading 212, move money or request brokerage credentials. Use the broker's own app for funding and orders you decide to place. [Official API terms](https://www.trading212.com/legal-documentation/API-Terms_EN.pdf)

## Run now

From this directory with Python 3.12:

```sh
python app.py
```

Open <http://127.0.0.1:8080>. Select **Example week** to inspect a reproducible five-session synthetic scenario. It needs no credentials or dependencies. The ledger in **Paper desk** starts empty. The example uses its own in-memory account and cannot affect the live-feed ledger.

## Connect real-time quotes

1. Create a free Alpaca paper-only account and generate its paper credentials. Set environment variables `ALPACA_DATA_KEY` and `ALPACA_DATA_SECRET` locally or in the host's secret settings. Keep secrets outside Git and chat. No live brokerage account is needed for this feed. [Alpaca paper accounts](https://docs.alpaca.markets/us/docs/paper-trading)
2. Install dependencies with `python -m pip install -r requirements.txt` and restart the app. It retrieves the US exchange calendar, including holidays and early closes, and a daily USD-per-EUR reference. The workstation clock must be synchronized.
3. Choose **Enable entries**. During a regular US session the desk should show **Receiving IEX quotes**, bid/ask and a recent timestamp. **Buy paper clip** requests one simulated entry at the next eligible quote. **Close paper position** pauses entries and attempts to exit on fresh quotes. **Pause entries** cancels a working buy. Existing positions retain risk and session exits.
4. Leave the service running for the whole regular session. No GPU is needed. A sleeping laptop or suspended dyno misses quotes. Local state is in SQLite. Use `PILOT_DB` to customize the path. Set `PILOT_PASSWORD` to enable Basic authentication as user `pilot`. The local listener binds to loopback.

IEX is one venue. It can differ from other exchanges and from the price available at a broker. The service samples up to four fresh quotes per second and records their arrival lag. The input is a real-time feed, while the fills are simulated. [Quote feed](https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data) · [FX reference](https://frankfurter.dev/v1/)

## Trading and risk rules

| Rule | Default |
|---|---|
| Cash contribution | €10 of virtual money once per observed exchange session |
| Maximum gross daily purchase spend | €10, including modeled FX fees. Selling does not replenish the daily allowance |
| Exposure | One long position at a time, €5 maximum per entry, at most two entry attempts per session |
| Entry | First upward cross 0.1% above the high of the previous five contiguous minute buckets, using sampled midprices. Maximum bid/ask spread 0.1% |
| Execution | Marketable paper limits with 0.1% tolerance, a later quote at least 250 ms after submission, 15-second expiry, no synthetic fill during a feed outage |
| Cost model | Bid/ask spread plus 5 basis points slippage and 15 basis points FX on each side. Uses a daily indicative FX rate |
| Exit | Estimated net position gain of 1.5%, loss of 1%, session close approaching, loss brake or operator exit |
| New-entry brakes | Marked daily loss of €0.20 or weekly loss of €0.50. Brakes latch for their respective periods |
| Market hours | No new entries in the first five or last twenty minutes. Attempts an exit in the final ten minutes |
| Data integrity | Rejects crossed books, zero sizes, out-of-order quotes, quotes older than two seconds and future timestamps |

Risk thresholds trigger an attempt to trade. Price gaps, limits or a disconnected feed can leave inventory open and produce larger losses. At the next session the worker prioritizes a carried position. The experiment uses one symbol and one deterministic rule, with no established forecasting edge. A no-trade day is a valid outcome.

## Interpreting performance

Net trading P&L = cumulative sell proceeds − cumulative purchase outlay + estimated EUR liquidation value of remaining shares. Each day starts from the previous observed mark. Paper credits never enter profit. Valuation includes estimated exit costs. For an open position during an outage, the last price is stale. An overnight gap after an outage is recognized at the next observed mark.

Winning-day rate includes flat complete sessions in the denominator. Eligibility requires a quote in the first two minutes and last minute, with no observed quote gap over two minutes. Partial days are visible in the daily table and weekly totals. Entirely unobserved days have no rows. Weekly totals should be compared with the official exchange calendar to identify missing sessions. The paper fill model omits queueing, venue-specific executions, funding charges, personal tax and hosting. Real account proceeds can differ. The FX fee assumption follows [Trading 212's Invest fee schedule](https://www.trading212.com/EN/terms/invest).

Evaluate a fixed version prospectively. Compare the 90% target alongside total net profit, weekly losses and drawdown. Maintaining €10 as cash produces €0 trading P&L. Subtract incremental host and data expenses from trading P&L when deciding whether to fund the strategy. The example week exercises the engine and supplies no evidence of an edge.

## Heroku

Use one always-on web dyno and Postgres. The web process contains the worker. Use a dedicated app and a separate database. A local SQLite file is unsuitable on Heroku because the filesystem is ephemeral. Deployment refuses to start without Postgres and a password of at least 20 characters. Use HTTPS with username `pilot`. [Heroku deployment](https://devcenter.heroku.com/articles/preparing-a-codebase-for-heroku-deployment)

For an existing, empty or dedicated Heroku app:

1. Attach a Heroku Postgres database (or configure an existing dedicated database as `DATABASE_URL`). Set `PILOT_PASSWORD`, `ALPACA_DATA_KEY` and `ALPACA_DATA_SECRET` under **Settings → Config Vars**.
2. With the Heroku CLI authenticated, from the GitHub repository root run the commands below. The subtree deploys only this service. Replace APP_NAME with your own app name. If Heroku rejects a non-fast-forward push, inspect its existing deployment before proceeding.
3. Select a Basic or other always-on web dyno. Start entries in the dashboard. A single worker is the supported configuration. Review app logs and dashboard quote status after restarts.

```sh
heroku git:remote -a APP_NAME
git subtree push --prefix=pilot heroku main
heroku ps:scale web=1:basic -a APP_NAME
```

One Basic dyno lists at US$7 per month and Essential-0 Postgres at US$5 per month. Existing resources can change the incremental price. [Dynos](https://devcenter.heroku.com/articles/dyno-sizes) · [Postgres](https://devcenter.heroku.com/articles/provisioning-heroku-postgres)

## Verification

Run `python -m unittest -v` from this directory. Tests cover two-sided costs, stale/future/duplicate events, concurrent writers, persistence, price gaps, the weekly halt, overspending after FX moves, empty sessions and working-order cancellation.

The UI and worker run locally with the Python standard library, except that a live data connection requires the WebSocket dependency and hosted Postgres requires the database driver. Use the order journal to inspect individual decisions and **Export paper fills** for the full execution ledger.
