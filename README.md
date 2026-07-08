# redis-leaderboard-demo

A hands-on companion to the leaderboard chapter of *System Design Interview
Vol 2* — Redis sorted sets powering a gaming leaderboard **and** a top-k
"trending news" feed, in ~300 lines of Python.

## Quickstart

```bash
# 1. A local Redis (any way you like)
redis-server --daemonize yes

# 2. Terminal walkthrough (leaderboard + trending, with commentary)
#    uv creates the venv and installs deps on first run — no setup step
uv run simulate.py

# 3. Live dashboard with simulated traffic
uv run uvicorn app:app
# open http://localhost:8000  — ranks shuffle in real time
```

(No [uv](https://docs.astral.sh/uv/)? `pip install redis fastapi 'uvicorn[standard]'`
and drop the `uv run` prefixes.)

## What's where

| File | What it shows |
|---|---|
| `leaderboard.py` | The classic pattern: one ZSET, `ZINCRBY` to score, `ZREVRANGE` for top-n, `ZREVRANK` for "what's my rank", rank-window slicing for "players around me" |
| `topk.py` | The trending/top-k pattern: `ZINCRBY` into hourly bucket ZSETs with TTLs, `ZUNIONSTORE` to merge a sliding window, cached briefly |
| `simulate.py` | Seeds both with realistic traffic and prints the interesting queries |
| `app.py` | FastAPI dashboard: background task fires ~20 events/sec, page polls the ZSET reads every second |
| `FORHARSH.md` | The full story: why sorted sets win here, how this maps to top-k and news-feed designs, pitfalls and lessons |

## API (when running `app.py`)

- `GET /api/top?n=10` — top players
- `GET /api/player/{name}` — rank, score, and neighbors for one player
- `POST /api/score/{name}?points=10` — award points
- `GET /api/trending?k=5` — top articles over the recent window
