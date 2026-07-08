"""
The answer to "is this also used in top-k news feeds and trending systems?" —
yes, and this file is the pattern, runnable.

'Trending news' / 'top-k hashtags' / 'hot posts this hour' are all the same
problem: count events per item over a *sliding time window*, then read the
k biggest counters. A single sorted set can't expire individual counts, so
the trick is TIME BUCKETING:

  1. Write path: every click/view does ZINCRBY on the sorted set for the
     current bucket, e.g. trending:2026-07-08-14 (one ZSET per hour).
     Each bucket gets a TTL so old ones clean themselves up.

  2. Read path: to get "top 10 in the last 6 hours", merge the last 6
     bucket ZSETs with ZUNIONSTORE (scores are summed) and ZREVRANGE the
     result. Cache the merged set for a few seconds — trending doesn't
     need to be real-time to the millisecond.

This exact shape appears all over Vol 2: the Top-K/Ad-click chapters pair it
with Count-Min Sketch when cardinality explodes (you can't hold a counter for
every URL on the internet, but you CAN hold every article your site published
this week — so exact ZSETs are usually enough). News-feed chapters use ZSETs
differently but adjacently: each user's feed cache is a sorted set of post
IDs scored by timestamp, so 'latest 20 posts' is one ZREVRANGE.
"""

import time

import redis

BUCKET_SECONDS = 3600  # 1-hour buckets; shrink to taste


class TrendingTracker:
    def __init__(self, client: redis.Redis, name: str = "news",
                 bucket_seconds: int = BUCKET_SECONDS):
        self.r = client
        self.name = name
        self.bucket_seconds = bucket_seconds

    def _bucket_key(self, ts: float) -> str:
        bucket = int(ts // self.bucket_seconds)
        return f"trend:{self.name}:{bucket}"

    def record_view(self, item: str, ts: float | None = None, weight: int = 1) -> None:
        """The write path: one atomic ZINCRBY into the current time bucket.

        The TTL means buckets vanish on their own once they age out of any
        window we'd query — no cleanup job needed.
        """
        ts = ts if ts is not None else time.time()
        key = self._bucket_key(ts)
        pipe = self.r.pipeline()
        pipe.zincrby(key, weight, item)
        pipe.expire(key, self.bucket_seconds * 48)  # keep 48 buckets around
        pipe.execute()

    def top(self, k: int = 10, window_buckets: int = 6,
            now: float | None = None) -> list[tuple[str, float]]:
        """The read path: merge the last N buckets, read the top k.

        ZUNIONSTORE sums each item's score across buckets, giving total
        views over the window. The merged set is cached briefly so a
        traffic spike of readers doesn't recompute it on every request.
        """
        now = now if now is not None else time.time()
        current = int(now // self.bucket_seconds)
        keys = [f"trend:{self.name}:{b}"
                for b in range(current - window_buckets + 1, current + 1)]
        dest = f"trend:{self.name}:merged:{current}:{window_buckets}"

        if not self.r.exists(dest):
            pipe = self.r.pipeline()
            pipe.zunionstore(dest, keys)
            pipe.expire(dest, 10)  # tiny cache; recomputed at most every 10s
            pipe.execute()

        return self.r.zrevrange(dest, 0, k - 1, withscores=True)

    def reset(self) -> None:
        for key in self.r.scan_iter(f"trend:{self.name}:*"):
            self.r.delete(key)
