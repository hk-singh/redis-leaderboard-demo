"""
The classic gaming leaderboard from System Design Interview Vol 2, Chapter 10,
built on a single Redis sorted set (ZSET).

Why a sorted set? It keeps every member ordered by score at all times:
  - update a score:            ZINCRBY   -> O(log N)
  - top 10:                    ZREVRANGE -> O(log N + 10)
  - my exact rank:             ZREVRANK  -> O(log N)
  - players around me:         ZREVRANGE on my rank window

Compare that to SQL: `ORDER BY score DESC LIMIT 10` is fine, but "what is
player X's rank?" is a full scan (`COUNT(*) WHERE score > x`), and doing that
per request for millions of players falls over. The ZSET's skip list gives
rank queries for free.
"""

import redis


class Leaderboard:
    def __init__(self, client: redis.Redis, name: str = "leaderboard"):
        self.r = client
        self.key = f"lb:{name}"

    def add_score(self, player: str, points: float) -> float:
        """Add points to a player's score (creates the player if new).

        ZINCRBY is atomic, so concurrent updates from many game servers
        never lose increments — no read-modify-write race.
        """
        return self.r.zincrby(self.key, points, player)

    def set_score(self, player: str, score: float) -> None:
        """Overwrite a player's score (e.g. 'best run' style leaderboards
        would use ZADD GT to only keep the higher value)."""
        self.r.zadd(self.key, {player: score})

    def top(self, n: int = 10) -> list[tuple[str, float, int]]:
        """The podium: top n players as (player, score, rank), rank is 1-based."""
        rows = self.r.zrevrange(self.key, 0, n - 1, withscores=True)
        return [(member, score, i + 1) for i, (member, score) in enumerate(rows)]

    def rank(self, player: str) -> int | None:
        """1-based rank of a player, or None if they aren't on the board.

        This is the query that justifies the whole design: O(log N) thanks
        to the skip list Redis uses under the hood.
        """
        r = self.r.zrevrank(self.key, player)
        return None if r is None else r + 1

    def score(self, player: str) -> float | None:
        return self.r.zscore(self.key, player)

    def around(self, player: str, window: int = 2) -> list[tuple[str, float, int]]:
        """The 'you are here' view: players ranked just above and below you.

        Fetch my rank, then slice the ZSET around it. Two O(log N) ops —
        this is how games show '#4,832 out of 2.1M' with neighbors.
        """
        my_rank = self.r.zrevrank(self.key, player)
        if my_rank is None:
            return []
        start = max(0, my_rank - window)
        rows = self.r.zrevrange(self.key, start, my_rank + window, withscores=True)
        return [(m, s, start + i + 1) for i, (m, s) in enumerate(rows)]

    def total_players(self) -> int:
        return self.r.zcard(self.key)

    def players_above_score(self, score: float) -> int:
        """How many players beat this score? ZCOUNT, also O(log N)."""
        return self.r.zcount(self.key, f"({score}", "+inf")

    def reset(self) -> None:
        self.r.delete(self.key)


def connect(host: str = "localhost", port: int = 6379) -> redis.Redis:
    return redis.Redis(host=host, port=port, decode_responses=True)
