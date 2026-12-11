import importlib.util
import runpy
from unittest.mock import MagicMock, patch

import pytest

from scrobble.fetch import _diff, main
from scrobble.types import YouTubeMusicTrack


def _make_track(video_id: str, title: str = "Song") -> YouTubeMusicTrack:
  return YouTubeMusicTrack(
    video_id=video_id,
    title=title,
    artists=["Artist"],
    duration="3:00",
    album=None,
    like_status="INDIFFERENT",
    duration_seconds=180,
  )


class TestDiff:
  def test_empty_previous_returns_empty(self) -> None:
    current = [_make_track("v1"), _make_track("v2")]
    assert _diff(current, []) == []

  def test_identical_snapshot_returns_empty(self) -> None:
    previous = ["v1", "v2", "v3"]
    current = [_make_track("v1"), _make_track("v2"), _make_track("v3")]
    assert _diff(current, previous) == []

  def test_new_tracks_at_top_are_detected(self) -> None:
    # user played v5 then v4; snapshot shifts down
    previous = ["v1", "v2", "v3"]
    current = [_make_track("v4"), _make_track("v5"), _make_track("v1"), _make_track("v2"), _make_track("v3")]
    # Wait — if user played v5 then v4, YT Music shows [v4, v5, v1, v2, v3]
    # v4 at i=0 not in prev → new; v5 at i=1 not in prev → new
    result = _diff(current, previous)
    assert len(result) == 2
    assert result[0].video_id == "v5"  # oldest first
    assert result[1].video_id == "v4"

  def test_replay_of_lower_track_is_detected(self) -> None:
    # user re-played v3 (was at pos 2, now at pos 0)
    previous = ["v1", "v2", "v3"]
    current = [_make_track("v3"), _make_track("v1"), _make_track("v2")]
    result = _diff(current, previous)
    assert len(result) == 1
    assert result[0].video_id == "v3"

  def test_replay_at_top_is_not_detected(self) -> None:
    # user re-played v1 which was already at top — position unchanged, blind spot
    previous = ["v1", "v2", "v3"]
    current = [_make_track("v1"), _make_track("v2"), _make_track("v3")]
    assert _diff(current, previous) == []

  def test_mix_of_new_and_replayed_tracks(self) -> None:
    # user played NEW, then v3 (prev pos 2), then NEW2
    previous = ["v1", "v2", "v3"]
    current = [
      _make_track("NEW2"),
      _make_track("v3"),
      _make_track("NEW1"),
      _make_track("v1"),
      _make_track("v2"),
    ]
    result = _diff(current, previous)
    assert [t.video_id for t in result] == ["NEW1", "v3", "NEW2"]  # oldest first

  def test_track_moved_down_is_not_new(self) -> None:
    # new play of v4 pushes v1 from pos 0 to pos 1 — v1 should not be flagged
    previous = ["v1", "v2", "v3"]
    current = [_make_track("v4"), _make_track("v1"), _make_track("v2"), _make_track("v3")]
    result = _diff(current, previous)
    assert len(result) == 1
    assert result[0].video_id == "v4"

  def test_video_id_absent_from_previous_is_new(self) -> None:
    # even deep in current, a brand-new video_id is still flagged
    previous = ["v1", "v2", "v3", "v4", "v5"]
    current = [
      _make_track("v1"),
      _make_track("v2"),
      _make_track("v3"),
      _make_track("v4"),
      _make_track("v5"),
      _make_track("vNEW"),
    ]
    # vNEW at i=5, sentinel > 5 → new
    result = _diff(current, previous)
    assert len(result) == 1
    assert result[0].video_id == "vNEW"

  def test_replay_followed_by_new_plays_is_detected(self) -> None:
    # v3 replayed, then NEW played on top: v3 sits below NEW but above untouched v1, v2
    previous = ["v1", "v2", "v3", "v4"]
    current = [_make_track(v) for v in ["NEW", "v3", "v1", "v2", "v4"]]
    result = _diff(current, previous)
    assert [t.video_id for t in result] == ["v3", "NEW"]

  def test_replay_pushed_down_by_new_plays_is_detected(self) -> None:
    # v4 (prev pos 3) replayed, then 3 new plays pushed it to index 3 — not above its old position
    previous = ["v1", "v2", "v3", "v4", "v5"]
    current = [_make_track(v) for v in ["N3", "N2", "N1", "v4", "v1", "v2", "v3", "v5"]]
    result = _diff(current, previous)
    assert [t.video_id for t in result] == ["v4", "N1", "N2", "N3"]


def _make_db(previous_ids: list[str] | None = None) -> MagicMock:
  db = MagicMock()
  db.get_history_snapshot.return_value = previous_ids or []
  return db


def _make_yt_client(tracks: list[YouTubeMusicTrack] | None = None, limit: int = 50) -> MagicMock:
  client = MagicMock()
  client.fetch_history.return_value = tracks or []
  client.history_limit = limit
  return client


class TestFetchMain:
  def test_inserts_new_tracks(self) -> None:
    tracks = [_make_track("v4"), _make_track("v1"), _make_track("v2"), _make_track("v3")]
    db = _make_db(previous_ids=["v1", "v2", "v3"])
    yt = _make_yt_client(tracks=tracks)
    with (
      patch("scrobble.fetch.PlayDb", return_value=db),
      patch("scrobble.fetch.YouTubeMusicClient", return_value=yt),
    ):
      main()
    db.insert_plays.assert_called_once()

  def test_no_new_tracks_skips_insert(self) -> None:
    tracks = [_make_track("v1"), _make_track("v2"), _make_track("v3")]
    db = _make_db(previous_ids=["v1", "v2", "v3"])
    yt = _make_yt_client(tracks=tracks)
    with (
      patch("scrobble.fetch.PlayDb", return_value=db),
      patch("scrobble.fetch.YouTubeMusicClient", return_value=yt),
    ):
      main()
    db.insert_plays.assert_not_called()

  def test_saves_snapshot_after_fetch(self) -> None:
    tracks = [_make_track("v4"), _make_track("v1"), _make_track("v2")]
    db = _make_db(previous_ids=["v1", "v2"])
    yt = _make_yt_client(tracks=tracks)
    with (
      patch("scrobble.fetch.PlayDb", return_value=db),
      patch("scrobble.fetch.YouTubeMusicClient", return_value=yt),
    ):
      main()
    db.save_history_snapshot.assert_called_once_with(["v4", "v1", "v2"])

  def test_saves_snapshot_even_when_no_new_tracks(self) -> None:
    tracks = [_make_track("v1"), _make_track("v2"), _make_track("v3")]
    db = _make_db(previous_ids=["v1", "v2", "v3"])
    yt = _make_yt_client(tracks=tracks)
    with (
      patch("scrobble.fetch.PlayDb", return_value=db),
      patch("scrobble.fetch.YouTubeMusicClient", return_value=yt),
    ):
      main()
    db.save_history_snapshot.assert_called_once_with(["v1", "v2", "v3"])

  def test_exception_exits_with_code_1(self) -> None:
    db = _make_db()
    db.init_schema.side_effect = RuntimeError("boom")
    with (
      patch("scrobble.fetch.PlayDb", return_value=db),
      pytest.raises(SystemExit) as exc_info,
    ):
      main()
    assert exc_info.value.code == 1

  def test_db_closed_on_exception(self) -> None:
    db = _make_db()
    db.init_schema.side_effect = RuntimeError("boom")
    with (
      patch("scrobble.fetch.PlayDb", return_value=db),
      pytest.raises(SystemExit),
    ):
      main()
    db.close.assert_called_once()

  def test_db_closed_on_success(self) -> None:
    db = _make_db()
    yt = _make_yt_client()
    with (
      patch("scrobble.fetch.PlayDb", return_value=db),
      patch("scrobble.fetch.YouTubeMusicClient", return_value=yt),
    ):
      main()
    db.close.assert_called_once()

  def test_dunder_main_calls_main(self) -> None:
    db = _make_db()
    yt = _make_yt_client()
    spec = importlib.util.find_spec("scrobble.fetch")
    assert spec is not None
    with (
      patch("scrobble.db.PlayDb", return_value=db),
      patch("scrobble.yt_music.youtube_music_client.YouTubeMusicClient", return_value=yt),
    ):
      runpy.run_path(spec.origin, run_name="__main__")
