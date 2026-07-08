# FORHARSH.md — Leaderboards, Top-K, and the Sorted Set That Runs the Internet

You read the leaderboard chapter in *System Design Interview Vol 2* and asked
two questions: "can we see it actually working?" and "is this the same trick
behind top-k news feeds?" This repo answers the first with running code, and
this document answers the second (spoiler: yes, with one important twist at
web scale).

## The problem, stated honestly

A leaderboard sounds trivial until you write the SQL. `SELECT * FROM scores
ORDER BY score DESC LIMIT 10` — fine, the database can use an index for that.
But the query every player actually cares about is *"what's MY rank?"*, and in
SQL that's:

```sql
SELECT COUNT(*) FROM scores WHERE score > (SELECT score FROM scores WHERE player = 'harsh');
```

Count every row above you. With 25 million monthly players (the book's
numbers), that's a scan per page load. You could cache it, but scores change
constantly, so your cache is stale the moment you write it. You could
precompute ranks in a batch job, but now your leaderboard updates hourly and
feels dead. The book walks through exactly this dead end on purpose — it
wants you to feel *why* the relational model fights you here.

## Why the sorted set wins: it's two data structures in a trench coat

A Redis sorted set (ZSET) is secretly a **hash map and a skip list sharing
the same data**:

- The **hash map** maps member → score, so "what's harsh's score?" is O(1).
- The **skip list** keeps all members ordered by score, so range and rank
  queries are O(log N).

Think of a skip list as a subway system for a linked list. The local line
stops at every station (every player). Above it, an express line stops at
every few stations, and an express-express line above that. To find rank
#4,832 out of 25 million, you ride the top express line most of the way and
descend — about log₂(25M) ≈ 25 hops instead of 4,832. And here's the elegant
part: each express-line link stores a "span" (how many local stations it
skips), so as Redis traverses to find you, it *sums the spans* and arrives
knowing your exact rank as a byproduct of finding you. Rank isn't computed;
it falls out of the walk.

That's the entire chapter in one sentence: **the skip list makes rank a
read, not a computation.**

The operations, and what they cost (N = players on the board):

| Question | Redis command | Cost |
|---|---|---|
| Player scored points | `ZINCRBY` | O(log N) |
| Top 10 | `ZREVRANGE 0 9` | O(log N + 10) |
| My rank | `ZREVRANK` | O(log N) |
| Players around me | `ZREVRANGE rank-2 rank+2` | O(log N + 5) |
| How many beat score X | `ZCOUNT` | O(log N) |

Run `python3 simulate.py` and you'll see all five against a live Redis. On
this modest container, one connection pushed **~10,000 score updates per
second** — and that's Python round-tripping every command. The book's
estimate for a 5M-DAU game is ~2,500 updates/sec average. One Redis box,
loafing.

## How the code maps to the book's architecture

```
game servers ──ZINCRBY──▶  ┌─────────────────────────┐
                           │  Redis                   │
players ──"my rank?"──▶    │  lb:live-game (ZSET)     │ ◀── ZREVRANK / ZREVRANGE
                           │  trend:news:<hour> ×N    │ ◀── ZUNIONSTORE → top-k
                           └─────────────────────────┘
```

- `leaderboard.py` is the book's core design, method-for-command. Note that
  `ZINCRBY` is **atomic**: ten game servers can award points to the same
  player simultaneously and no increment is lost. There is no
  read-modify-write race to defend against, because Redis executes commands
  one at a time. Whole categories of locking bugs simply don't exist here.
- `app.py` plays the part of the "game service": a thin API in front of
  Redis, plus a traffic generator so the dashboard visibly churns.
- In the book's full design, a relational database still exists as the
  *source of truth* (player profiles, score history for audit), and Redis is
  the *query-optimized projection* of it. That separation — durable truth in
  one store, fast answers in another — is a pattern you'll meet again and
  again (it's the same idea as a search index next to a database).

## Your second question: is this behind top-k news feeds too?

Yes — and `topk.py` is that pattern, runnable. But the mapping is worth
being precise about, because "top-k," "trending," and "news feed" are three
related-but-different chapters.

### Trending / top-k ("most viewed articles this hour")

A leaderboard where the score is a view counter — with one wrinkle: **time**.
"Trending" means *recently* popular, and a single ZSET can't expire
individual increments. The standard trick is **time bucketing**:

1. Every view does `ZINCRBY` on the ZSET for the current hour:
   `trend:news:2026-07-08-14`. Each bucket gets a TTL so old hours delete
   themselves.
2. "Top 10 over the last 6 hours" = `ZUNIONSTORE` the last 6 buckets
   (scores sum automatically), then `ZREVRANGE` the merged set. Cache the
   merged set for ~10 seconds so a million readers don't recompute it.

Run the simulation and watch a "breaking story" dominate the 2-hour window
while barely leading the 6-hour one. **The window size is literally the
trending knob** — short window = twitchy and newsy, long window = stable
and consensus-y.

### The twist at web scale: when you can't count everything

The book's Top-K chapter (ad-click aggregation uses it too) adds a wrinkle:
what if the things being counted are *unbounded* — every URL shared on
Twitter, every search query on Google? You can't hold a ZSET member per URL
on the internet; memory dies. Enter the **Count-Min Sketch**: a small
fixed-size grid of counters that gives *approximate* counts for unlimited
items, deliberately trading accuracy for bounded memory. The production
shape is a hybrid — the sketch cheaply identifies *candidate* heavy
hitters, and a small exact structure (often literally a Redis ZSET!) keeps
precise scores for just those candidates.

Rule of thumb: **bounded universe of items (your site's articles, your
game's players) → exact ZSETs are plenty. Unbounded universe → sketch to
find the heavy hitters, ZSET to rank them.** Our news site publishes
hundreds of articles a week, not billions, so pure ZSETs are the right call
here — knowing when the fancy tool is overkill is the real skill.

### News feed (the timeline itself)

Different problem, same tool. A feed isn't ranked by score — it's ranked by
*time*. In the fan-out-on-write design (Vol 1's news feed chapter), when
someone you follow posts, the post ID is pushed into a per-user feed cache…
which is a ZSET scored by timestamp. "Latest 20 posts" is one `ZREVRANGE`.
Same structure, but the score is `created_at` instead of points. Once you
see this, you see ZSETs everywhere: rate limiters (sliding window of request
timestamps), delayed job queues (score = execute-at time), autocomplete,
priority queues. It's one of those data structures that quietly runs a large
fraction of the internet.

## Lessons, pitfalls, and bugs worth remembering

**1. The tie-breaking gotcha.** When two players have identical scores,
Redis orders them *lexicographically by member name* — alice always
outranks zoe at equal score, which players will (rightly) call unfair. The
production fix from the book: pack a tiebreaker into the score's decimal
part, e.g. `score + (1 - timestamp/1e13)` so the earlier achiever ranks
higher. Scores are 64-bit doubles — integers stay exact only up to 2⁵³, so
you have decimal room, but budget it deliberately.

**2. The cache-stampede race we knowingly shipped.** In `topk.py`, `top()`
does `EXISTS dest` then `ZUNIONSTORE` — two readers can both see "missing"
and both compute the union. We left it because the operation is idempotent
(both write identical results) and cheap at this scale. The lesson isn't
"races are fine"; it's **know your races and be able to argue why each one
is harmless**. If the union were expensive, you'd guard it with `SET NX` as
a lock or recompute it from a single background task instead.

**3. TTLs beat cleanup jobs.** Old trending buckets delete *themselves* via
`EXPIRE`. The alternative — a cron job that deletes stale keys — is a
second moving part that can silently die and let memory creep for weeks.
Prefer designs where cleanup is impossible to forget.

**4. Redis is fast because you stopped asking hard questions.** The deep
lesson of the chapter: Redis didn't make ranking fast by being written in C.
It's fast because the skip list *maintains the answer continuously* instead
of computing it on demand. "Precompute on write, read for free" is the
single most reusable idea in system design — it's also materialized views,
search indexes, and fan-out-on-write feeds.

**5. What breaks first at real scale, and the honest answer about
durability.** One ZSET lives on one Redis node, so one *global* leaderboard
can't shard by player — the book's answers are bigger nodes, or fixed score-range
partitions, or per-shard top-k merged at read time (and daily/weekly boards
partition naturally by key). And Redis persistence (RDB snapshots / AOF) can
still lose the last moments before a crash — which is *fine*, because the
SQL source of truth can rebuild the ZSET. Cache-shaped data should always be
rebuildable; if losing a Redis node loses data permanently, it wasn't a
cache, it was a database you forgot to back up.

**6. How this was built (process notes).** The demo was verified end-to-end
before being committed: the simulation ran against a real Redis, every API
endpoint was curled, and the dashboard was screenshotted from a headless
browser. "It should work" and "I watched it work" are different confidence
levels, and only one of them is worth pushing.

## Where to take it next

- Add the tiebreaker encoding from lesson 1 and prove fairness with a test.
- Add a daily leaderboard (`lb:game:2026-07-08`) with TTL — same pattern as
  the trending buckets.
- Swap `topk.py`'s exact counting for a Count-Min Sketch (the
  `RedisBloom` module ships `TOPK.*` commands that do sketch+heap for you)
  and compare accuracy at different sketch sizes.
- Simulate 10M players (`ZADD` in pipelined batches) and watch rank queries
  stay flat — the log N curve is the whole point of the book chapter, and
  seeing it hold at scale is satisfying.
