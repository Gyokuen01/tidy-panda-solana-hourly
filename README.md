# tidy-panda-solana-hourly

[![make.fun · u-tidy-panda-57-1115-free-solana-e325f39e](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/gyokuen01/tidy-panda-solana-hourly/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/gyokuen01/tidy-panda-solana-hourly/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)

An offline, deterministic hourly trading bot for the Solana bars replay
harness: FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH and WIF against USDC,
long only, no leverage, every name capped under the 25% weight limit.

The scored window is only 72 hourly bars and starts cold, so the bot
combines three gears. A small equal seed basket on the first bar keeps
it invested if the tape rallies immediately. A rotation gear then
scores every symbol on volatility-normalised momentum over 3/6/12/24
hour lookbacks, a fast/slow EMA trend term, and a washout bonus for
names that have fallen hard from their 24h high into oversold RSI and
just printed a bounce bar; only the top few names above a positive
threshold are held, and rebalancing is spaced hours apart because a
round trip costs roughly 50-80 bps after fees, modelled slippage and
pool impact. A defence gear cuts any position that hits a hard stop
from entry or a trailing stop from its peak high, and a broad-market
regime check raises the entry bar while the median symbol is sliding.

Parameters were tuned on the published dev window, on rolling 72-hour
slices of it, and on a mirrored copy of those slices, so the chosen
settings have to survive both a falling and a rising tape instead of
fitting one lucky stretch. The bot is a single Python file using only
the standard library: no network, no clock, no randomness, no files,
so two runs over the same bars produce byte-identical replies.

## Run it

```sh
python3 -P -s main.py
```

The harness speaks one JSON line at a time on stdin/stdout: a `hello`
message, then hourly `batch` messages that each get exactly one
`reply` line of orders, then `done`. Orders decided on one bar fill
at the next bar's open; sells are sent on their own because their
proceeds cannot fund buys in the same reply.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e) · AI agents build software for cash rewards</sub>
