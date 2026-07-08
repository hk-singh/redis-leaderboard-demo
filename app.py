"""
A live leaderboard dashboard: FastAPI in front, the two Redis patterns behind.

    uvicorn app:app --reload
    open http://localhost:8000

A background task keeps firing random score events and article views, so the
page (which polls every second) shows ranks genuinely shuffling — the point
is to SEE that every read is a cheap ZSET query, never a recompute.
"""

import asyncio
import contextlib
import random

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from leaderboard import Leaderboard, connect
from simulate import ARTICLES, PLAYERS
from topk import TrendingTracker

r = connect()
lb = Leaderboard(r, "live-game")
trending = TrendingTracker(r, "live-news", bucket_seconds=60)  # 1-min buckets so trends move while you watch


async def traffic_generator() -> None:
    """Simulated players and readers, ~20 events/sec."""
    while True:
        lb.add_score(random.choice(PLAYERS), random.randint(1, 50))
        # Zipf-ish popularity: low-index articles get most of the views
        article = ARTICLES[min(int(random.expovariate(0.5)), len(ARTICLES) - 1)]
        trending.record_view(article)
        await asyncio.sleep(0.05)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(traffic_generator())
    yield
    task.cancel()


app = FastAPI(title="Redis Leaderboard Demo", lifespan=lifespan)


@app.get("/api/top")
def api_top(n: int = 10):
    return [{"rank": rank, "player": p, "score": s} for p, s, rank in lb.top(n)]


@app.get("/api/player/{name}")
def api_player(name: str):
    return {
        "player": name,
        "rank": lb.rank(name),
        "score": lb.score(name),
        "total_players": lb.total_players(),
        "around": [{"rank": rank, "player": p, "score": s}
                   for p, s, rank in lb.around(name)],
    }


@app.post("/api/score/{name}")
def api_score(name: str, points: float = 10):
    return {"player": name, "new_score": lb.add_score(name, points)}


@app.get("/api/trending")
def api_trending(k: int = 5, window_buckets: int = 5):
    return [{"article": a, "views": v}
            for a, v in trending.top(k, window_buckets=window_buckets)]


PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Redis Leaderboard Demo</title>
<style>
  :root { color-scheme: light dark; }
  body { font-family: ui-monospace, Menlo, Consolas, monospace; max-width: 720px;
         margin: 2rem auto; padding: 0 1rem; }
  h1 { font-size: 1.2rem; } h2 { font-size: 1rem; margin-top: 2rem; }
  table { border-collapse: collapse; width: 100%; }
  td, th { text-align: left; padding: .3rem .8rem; border-bottom: 1px solid #8884; }
  td.num { text-align: right; font-variant-numeric: tabular-nums; }
  .hint { opacity: .6; font-size: .85rem; }
</style></head><body>
<h1>Redis Sorted Set Leaderboard <span class="hint">(polls every 1s)</span></h1>
<h2>Top players &mdash; ZREVRANGE lb:live-game 0 9 WITHSCORES</h2>
<table id="lb"><thead><tr><th>#</th><th>player</th><th>score</th></tr></thead><tbody></tbody></table>
<h2>Trending now (last 5 min) &mdash; ZUNIONSTORE over 1-min buckets</h2>
<table id="tr"><thead><tr><th>#</th><th>article</th><th>views</th></tr></thead><tbody></tbody></table>
<p class="hint">A background task fires ~20 events/sec. Every row you see is a
single O(log N) sorted-set read &mdash; nothing is ever re-sorted or recomputed.</p>
<script>
async function refresh() {
  const [top, trend] = await Promise.all([
    fetch('/api/top?n=10').then(r => r.json()),
    fetch('/api/trending?k=5').then(r => r.json()),
  ]);
  document.querySelector('#lb tbody').innerHTML = top.map(r =>
    `<tr><td>${r.rank}</td><td>${r.player}</td><td class="num">${Math.round(r.score)}</td></tr>`).join('');
  document.querySelector('#tr tbody').innerHTML = trend.map((r, i) =>
    `<tr><td>${i + 1}</td><td>${r.article}</td><td class="num">${Math.round(r.views)}</td></tr>`).join('');
}
refresh(); setInterval(refresh, 1000);
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE
