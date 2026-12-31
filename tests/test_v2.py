from unittest.mock import MagicMock
import pytest
import yt_dlp

import imd_v2


def test_search_only_returns_video_choices(monkeypatch):
    factory = MagicMock()
    extract = factory.return_value.__enter__.return_value.extract_info
    extract.return_value = {"entries": [
        {"id": "abcdefghijk", "title": "First", "channel": "One", "duration": 20},
        None, {"id": "../../invalid"}, {"id": "ZYXWVUTSRQP", "title": "Second"}
    ]}
    monkeypatch.setattr(yt_dlp, "YoutubeDL", factory)
    results = imd_v2.search("  music  ")
    extract.assert_called_once_with("ytsearch5:music", download=False)
    assert [item["id"] for item in results["items"]] == ["abcdefghijk", "ZYXWVUTSRQP"]
    assert "cookiesfrombrowser" not in factory.call_args.args[0]


@pytest.mark.parametrize("text", ["", "https://example.com/audio", "https://open.spotify.com.evil/track/123", "a" * 301])
def test_reject_invalid_search(text):
    with pytest.raises(ValueError):
        imd_v2.search(text)


def test_library_containment_and_analysis(tmp_path, monkeypatch):
    root = tmp_path / "music"
    root.mkdir()
    track = root / "Voice [123].wav"
    track.write_bytes(b"sound")
    (tmp_path / "private.wav").write_bytes(b"other")
    (root / "notes.txt").write_text("hello")
    assert [item["title"] for item in imd_v2.library(root)] == ["Voice"]
    assert imd_v2.local_file(root, track.name) == track
    for name in ("../private.wav", str(tmp_path / "private.wav"), "notes.txt", "missing.mp3"):
        with pytest.raises(ValueError):
            imd_v2.local_file(root, name)
    probe = MagicMock(return_value={"codec": "wav"})
    monkeypatch.setattr(imd_v2, "analyze_audio_file", probe)
    imd_v2.analyze(track)
    imd_v2.analyze(track)
    assert probe.call_count == 1
    track.write_bytes(b"new sound")
    imd_v2.analyze(track)
    assert probe.call_count == 2


@pytest.mark.parametrize("header,expected", [
    (None, (0, 99)), ("bytes=3-9", (3, 9)), ("bytes=30-", (30, 99)),
    ("bytes=-10", (90, 99)), ("bytes=99-123", (99, 99))
])
def test_player_position(header, expected):
    assert imd_v2.byte_range(header, 100) == expected


@pytest.mark.parametrize("header", ["bytes=100-", "bytes=-", "bytes=7-4", "bytes=0-2,5-6"])
def test_out_of_range(header):
    with pytest.raises(ValueError):
        imd_v2.byte_range(header, 100)


def test_list_google_sheet_keeps_tab_and_rejects_private_redirect(monkeypatch):
    import requests
    result = MagicMock()
    result.__enter__.return_value = result
    result.is_redirect = False
    result.headers = {"Content-Type": "text/csv"}
    result.iter_content.return_value = [b"Musica\n", b"Track"]
    get = MagicMock(return_value=result)
    monkeypatch.setattr(requests, "get", get)
    url = "https://docs.google.com/spreadsheets/d/abc123/edit#gid=77"
    assert imd_v2.google_csv(url, 1000) == b"Musica\nTrack"
    assert get.call_args.args[0].endswith("/abc123/export?format=csv&gid=77")
    with pytest.raises(ValueError, match="25 MB"):
        imd_v2.google_csv(url, 2)
    result.is_redirect = True
    result.headers = {"Location": "https://accounts.google.com/login"}
    with pytest.raises(ValueError, match="exige login"):
        imd_v2.google_csv(url, 1000)
    with pytest.raises(ValueError):
        imd_v2.google_csv("https://localhost/file", 1000)
    assert get.call_count == 3


def test_list_csv_and_text_preview_without_persisting(monkeypatch):
    import app_server
    monkeypatch.setattr(app_server, "save_import_csv", lambda *args: pytest.fail("preview only"))
    csv = "artista;música;gênero\nBanda;Faixa;Pop".encode()
    item = app_server.parse_import_file("lista.csv", csv, preview_only=True)["rows"][0]
    assert item == {"artist":"Banda", "title":"Faixa", "genre":"Pop", "spotify_url":""}
    txt = "Banda – Faixa\nSó título".encode()
    rows = app_server.parse_import_file("lista.txt", txt, preview_only=True)["rows"]
    assert [r["title"] for r in rows] == ["Faixa", "Só título"]


@pytest.mark.parametrize("fmt", ["wav", "mp3", "m4a", "flac"])
def test_list_output_keeps_previous_formats(tmp_path, monkeypatch, fmt):
    import music_downloader as worker
    monkeypatch.setattr(worker, "MUSIC_DIR", str(tmp_path))
    monkeypatch.setattr(worker, "LIST_OUTPUT", True)
    monkeypatch.setattr(worker, "AUDIO_FORMAT", fmt)
    assert worker.track_folder("") == str(tmp_path)
    assert worker.track_folder("Vozes") == str(tmp_path / "Vozes")
    opts = worker.yt_dlp_opts(str(tmp_path), "Track", False)
    assert opts["postprocessors"][0]["preferredcodec"] == fmt
    other = "wav" if fmt == "mp3" else "mp3"
    original = tmp_path / ("Track." + other)
    original.write_bytes(b"old")
    assert worker.find_downloaded_file(str(tmp_path), "Track", "." + fmt) is None
    output = tmp_path / ("Track." + fmt)
    output.write_bytes(b"new")
    assert worker.find_downloaded_file(str(tmp_path), "Track", "." + fmt) == str(output)
    assert original.read_bytes() == b"old"


def test_list_worker_receives_preferences(tmp_path, monkeypatch):
    import app_server
    monkeypatch.setattr(app_server, "IMPORT_DIR", tmp_path)
    monkeypatch.setattr(app_server, "IMPORTS", {})
    monkeypatch.setattr(app_server, "active_task", lambda kind: None)
    launch = MagicMock()
    monkeypatch.setattr(app_server, "start_background_task", launch)
    options = {"list_format": "wav", "list_destination": str(tmp_path / "Audio files")}
    app_server.start_rows_download_task([{"Musica":"Track"}], options)
    args = launch.call_args.args[1]
    assert args[args.index("--list-format")+1] == "wav"
    assert args[args.index("--list-destination")+1] == options["list_destination"]
    assert not app_server.start_rows_download_task([{"Musica":"Track"}], {"list_format":"bad"})["ok"]
    assert launch.call_count == 1


def test_library_index_refresh_and_restart(tmp_path, monkeypatch):
    import imd_library
    root = tmp_path / "music"
    root.mkdir()
    db = tmp_path / "state" / "index.sqlite3"
    track = root / "A.mp3"
    track.write_bytes(b"test")
    read = MagicMock(return_value={"title": "Um", "artist": "Artista", "album": "Album"})
    monkeypatch.setattr(imd_library, "read_metadata", read)
    first = imd_library.scan(root, db)
    assert first[0]["artist"] == "Artista"
    assert imd_library.scan(root, db) == first
    assert read.call_count == 1
    track.write_bytes(b"updated")
    read.return_value = {"title": "Dois"}
    second = imd_library.scan(root, db)
    assert second[0]["title"] == "Dois"
    assert second[0]["added"] == first[0]["added"]
    assert read.call_count == 2
    track.unlink()
    assert imd_library.scan(root, db) == []
    assert db.is_file()


def test_library_metadata_and_art(monkeypatch, tmp_path):
    import imd_library
    media = MagicMock(spec=["tags", "info"])
    picture = b"\xff\xd8\xff" + b"image"
    media.tags = {"©nam":["Title"], "©ART":["Artist"], "©alb":["Album"], "covr":[picture]}
    media.info.length = 189.0
    monkeypatch.setattr(imd_library.mutagen, "File", lambda path: media)
    assert imd_library.read_metadata(tmp_path/"test.m4a") == {
        "artist":"Artist", "title":"Title", "album":"Album", "duration":189, "cover":True}
    assert imd_library.artwork(media) == ("image/jpeg", picture)
    media.tags["covr"] = [b"<svg>"]
    assert imd_library.artwork(media) is None

