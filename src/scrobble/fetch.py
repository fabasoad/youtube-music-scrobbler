import sys

from loguru import logger

from scrobble.db import PlayDb
from scrobble.types import YouTubeMusicTrack
from scrobble.yt_music.youtube_music_client import YouTubeMusicClient


def _unmoved_indices(positions: list[int | None]) -> set[int]:
  """Indices of the longest subsequence of tracks whose snapshot positions are strictly increasing."""
  n: int = len(positions)
  length: list[int] = [0] * n
  parent: list[int] = [-1] * n
  for i in range(n):
    pos_i: int | None = positions[i]
    if pos_i is None:
      continue
    length[i] = 1
    for j in range(i):
      pos_j: int | None = positions[j]
      if pos_j is not None and pos_j < pos_i and length[j] + 1 > length[i]:
        length[i] = length[j] + 1
        parent[i] = j
  kept: set[int] = set()
  best: int = max(range(n), key=lambda k: length[k], default=-1)
  while best >= 0 and length[best] > 0:
    kept.add(best)
    best = parent[best]
  return kept


def _diff(current: list[YouTubeMusicTrack], previous_ids: list[str]) -> list[YouTubeMusicTrack]:
  if not previous_ids:
    return []

  prev_pos: dict[str, int] = {vid: i for i, vid in enumerate(previous_ids)}
  # Tracks that were not replayed keep their relative order from the snapshot (they only shift down as new
  # plays are added above them), so they form the longest increasing run of snapshot positions. Everything
  # else is a new play or a replay that moved up.
  kept: set[int] = _unmoved_indices([prev_pos.get(t.video_id) for t in current])
  return [t for i, t in reversed(list(enumerate(current))) if i not in kept]


def main() -> None:
  logger.remove()
  logger.add(sys.stderr, format="{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {message}")

  db = PlayDb()
  try:
    db.init_schema()
    yt_client = YouTubeMusicClient()
    current: list[YouTubeMusicTrack] = yt_client.fetch_history()
    previous_ids: list[str] = db.get_history_snapshot()
    new_tracks: list[YouTubeMusicTrack] = _diff(current, previous_ids)

    if new_tracks:
      db.insert_plays(new_tracks)
      logger.info("Fetch done. {} new track(s) saved.", len(new_tracks))
    else:
      logger.info("Fetch done. No new tracks.")

    db.save_history_snapshot([t.video_id for t in current])

  except Exception as e:
    logger.exception("Fetch error: {}", e)
    sys.exit(1)
  finally:
    db.close()


if __name__ == "__main__":
  main()
