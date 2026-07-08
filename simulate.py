"""
A terminal walkthrough of both patterns. Run it and read the output top to
bottom — it mirrors the flow of the leaderboard chapter:

    python3 simulate.py

Seeds a game with players, fires thousands of random score events, then asks
the questions that matter: who's on top, what's MY rank, who's around me?
Then does the same for a fake news site to show the top-k/trending pattern.
"""

import random
import time

from leaderboard import Leaderboard, connect
from topk import TrendingTracker

PLAYERS = [
    "alice", "bob", "carol", "dave", "erin", "frank", "grace", "heidi",
    "ivan", "judy", "mallory", "niaj", "olivia", "peggy", "harsh", "sybil",
    "trent", "uma", "victor", "wendy",
]

ARTICLES = [
    "fed-cuts-rates", "spacex-mars-landing", "ai-passes-bar-exam",
    "world-cup-final", "new-iphone-leak", "crypto-rally",
    "election-results", "heatwave-warning", "openai-vs-anthropic",
    "local-cat-rescued",
]


def print_rows(rows, highlight: str | None = None) -> None:
    for member, score, rank in rows:
        marker = "  <-- you" if member == highlight else ""
        print(f"      #{rank:<3} {member:<10} {score:>8.0f}{marker}")


def run_leaderboard_demo(r) -> None:
    lb = Leaderboard(r, "demo-game")
    lb.reset()

    print("=" * 60)
    print("PART 1: THE GAMING LEADERBOARD (one sorted set)")
    print("=" * 60)

    n_events = 5000
    t0 = time.perf_counter()
    for _ in range(n_events):
        lb.add_score(random.choice(PLAYERS), random.randint(1, 100))
    elapsed = time.perf_counter() - t0
    print(f"\n  Fired {n_events} ZINCRBY score events in {elapsed:.2f}s "
          f"({n_events / elapsed:,.0f} updates/sec on one connection)")

    print(f"\n  Top 5 (ZREVRANGE 0 4):")
    print_rows(lb.top(5))

    me = "harsh"
    print(f"\n  {me}'s rank (ZREVRANK): #{lb.rank(me)} of {lb.total_players()} "
          f"with {lb.score(me):.0f} points")

    print(f"\n  Players around {me} (rank window +/-2):")
    print_rows(lb.around(me, window=2), highlight=me)

    my_score = lb.score(me)
    print(f"\n  Players strictly beating {my_score:.0f} points (ZCOUNT): "
          f"{lb.players_above_score(my_score)}")


def run_trending_demo(r) -> None:
    print("\n" + "=" * 60)
    print("PART 2: TOP-K TRENDING NEWS (time-bucketed sorted sets)")
    print("=" * 60)

    tracker = TrendingTracker(r, "demo-news")
    tracker.reset()

    # Simulate 6 hours of traffic. Most articles get steady background
    # reads, but a story breaks 2 hours ago and dominates recent buckets —
    # exactly the shape a trending algorithm must surface.
    now = time.time()
    n_views = 0
    for hours_ago in range(6, 0, -1):
        ts = now - hours_ago * 3600
        for _ in range(500):
            tracker.record_view(random.choice(ARTICLES), ts=ts)
            n_views += 1
        if hours_ago <= 2:  # the breaking story spikes
            for _ in range(800):
                tracker.record_view("spacex-mars-landing", ts=ts)
                n_views += 1

    print(f"\n  Recorded {n_views} article views across 6 hourly buckets")

    print("\n  Top 5 over the last 6 hours (ZUNIONSTORE of 6 buckets):")
    for i, (article, views) in enumerate(tracker.top(5, window_buckets=6, now=now), 1):
        print(f"      #{i} {article:<22} {views:>6.0f} views")

    print("\n  Top 5 over the last 2 hours only (the spike window):")
    for i, (article, views) in enumerate(tracker.top(5, window_buckets=2, now=now), 1):
        print(f"      #{i} {article:<22} {views:>6.0f} views")

    print("\n  Note how the breaking story ranks higher on the short window —")
    print("  the window size IS the 'trending' knob.")


if __name__ == "__main__":
    r = connect()
    random.seed(42)  # reproducible demo
    run_leaderboard_demo(r)
    run_trending_demo(r)
    print()
