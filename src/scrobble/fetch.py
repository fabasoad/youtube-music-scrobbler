import sys

from loguru import logger

from scrobble.db import PlayDb
from scrobble.types import YouTubeMusicTrack
from scrobble.yt_music.youtube_music_client import YouTubeMusicClient


class HistoryOrderError(Exception):
  pass


def _diff(current: list[YouTubeMusicTrack], previous_ids: list[str]) -> list[YouTubeMusicTrack]:
  if not previous_ids:
    return []

  prev_pos: dict[str, int] = {vid: i for i, vid in enumerate(previous_ids)}
  sentinel: int = len(current) + 1
  new_plays: list[YouTubeMusicTrack] = []
  last_kept_pos: int = -1
  first_kept_idx: int | None = None
  for i, track in enumerate(current):
    pos: int = prev_pos.get(track.video_id, sentinel)
    if pos > i:
      # A replayed track (present in the snapshot) can only have moved to the top of the list, i.e. above
      # every track that did not move up.
      if pos != sentinel and first_kept_idx is not None:
        raise HistoryOrderError(f"Replayed track {track.video_id!r} found below an unmoved track.")
      new_plays.append(track)
    else:
      # Tracks that did not move up must keep the relative order they had in the snapshot.
      if pos < last_kept_pos:
        raise HistoryOrderError("Unchanged tracks changed their relative order.")
      last_kept_pos = pos
      if first_kept_idx is None:
        first_kept_idx = i
  return list(reversed(new_plays))


def main() -> None:
  logger.remove()
  logger.add(sys.stderr, format="{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {message}")

  db = PlayDb()
  try:
    db.init_schema()
    yt_client = YouTubeMusicClient()
    current: list[YouTubeMusicTrack] = yt_client.fetch_history()
    previous_ids: list[str] = db.get_history_snapshot()
    try:
      new_tracks: list[YouTubeMusicTrack] = _diff(current, previous_ids)
    except HistoryOrderError:
      logger.error("Previous snapshot: {}", previous_ids)
      logger.error("Current history: {}", [t.video_id for t in current])
      raise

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
