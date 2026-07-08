# Analysis scripts (offline, run inside the backend container)

The research scripts behind the strategy decisions logged in
`vault/05_Trading_Logs/2026-07-01_Exit_Sweep.md`. Read-only against
the DB; run on the droplet:

    docker cp scripts/<name>.py crypto-bot-backend-1:/tmp/
    docker exec crypto-bot-backend-1 python /tmp/<name>.py > out.txt

- `exit_sweep.py` — replay closed paper trades under alternative exit
  ladders at flat slippage assumptions (2026-07-01).
- `exit_sweep2.py` — same with exact bonding-curve costs, lagged entry
  fills, position-size grid, walk-forward split (2026-07-01).
- `entry_sweep.py` — replay near-graduation tokens through the
  production scoring path under a grid of entry-gate configs
  (2026-07-07). NOTE: absolute PnL is biased down on pre-2026-07-04
  data (watcher truncation); trust relative comparisons only.
