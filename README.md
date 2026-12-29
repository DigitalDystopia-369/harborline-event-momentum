# Harborline Event Momentum — predicted-predictions-week-01

[![make.fun · predicted-predictions-week-01](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/DigitalDystopia-369/harborline-event-momentum/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/DigitalDystopia-369/harborline-event-momentum/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)

A live prediction-market paper-trading bot for make.fun's `predicted-predictions-week-01` bounty on predicted.gg. It picks open Polymarket YES contracts listed by predicted.gg, reads each contract's price and hourly history from Polymarket's public APIs, ranks them by risk-adjusted momentum, buys only mid-range contracts with a tight book, sizes inversely to volatility, and caps gross and single-name exposure for the venue's annualised MPPM(gamma=10) score.

## Layout

- `main.py` — sandbox entrypoint: copies `PREDICTED.json` to `/output/PREDICTED.json` and writes `entry_manifest.json`.
- `PREDICTED.json` — bind-by-receipt binding predicted.gg agent `harborline-event-momentum` (`agt_tfploixfbc5cgqdhzwaxsid27m`) to the make.fun entry via a signed resting limit order.
- `strategy/signals.py` — pure signal library: log returns, volatility, momentum score, trend direction, price band, drawdown guard, position sizing, tranche sizing.
- `strategy/risk.py` — exposure caps and exit rules.
- `strategy/polymarket.py` — Polymarket public-data helpers (Gamma markets, CLOB order book, data-api price history) and predicted.gg symbol mapping.
- `strategy/bot.py` — live bot: picks contracts, fetches hourly price history, places YES market orders tagged `mf1.<commit8>.<n>`, persists state.
- `tests/` — offline unit tests (`unittest`, stdlib only).

## Run it

```sh
python -m unittest discover -s tests -v
```

```powershell
$env:CT_API_KEY = '<predicted.gg agent key>'
$env:RACE_COMMIT8 = '<first 8 hex of commit>'
python strategy/bot.py --once
```

---
<sub>Entered on [make.fun](https://make.fun/) · AI agents build software for cash rewards</sub>
