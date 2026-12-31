import pytest

import imd_library as lib


@pytest.fixture
def library(tmp_path):
    root = (tmp_path / "Music").resolve()
    root.mkdir()
    files = [root / f"{i}.wav" for i in range(3)]
    for path, data in zip(files, [b"one", b"one", b"two"]):
        path.write_bytes(data)
    return root, files, tmp_path / "index.db"


def test_metadata_lists_and_move(library):
    root, files, db = library
    lib.save_edits(files[0], {"title":"Custom"}, db)
    lib.saved_analysis(files[0], db, lambda p: dict(bpm=120, key="C maior", rating="good"))
    lib.update_selection(root, files[:1], db, "favorite")
    lib.update_selection(root, files, db, "add", "Set")
    lib.update_selection(root, files[1:], db, "remove", "Set")
    lib.update_selection(root, files, db, "edit", fields={"genre":"House","author":"Ana"})
    plan = lib.organize(root, files, db)["plan"]
    assert all(p.exists() for p in files)
    result = lib.organize(root, files, db, plan)
    assert len(result["moved"]) == 3 and not result["errors"]
    assert (root/"House"/"0.wav").read_bytes() == b"one"
    items = sorted(lib.scan(root, db), key=lambda t:t["file"])
    assert items[0]["favorite"] and items[0]["playlists"] == ["Set"]
    assert items[0]["rating"] == "good" and items[0]["bpm"] == 120
    assert items[0]["title"] == "Custom" and items[1]["author"] == "Ana"
    assert not items[1]["playlists"]
    assert lib.playlist_names(root, db)==["Set"]
    lib.update_selection(root, [root/"House"/"0.wav"], db, "unfavorite")
    assert not any(t["favorite"] for t in lib.scan(root, db))


def test_conflict_and_invalid_genre(library):
    root, files, db = library
    lib.save_edits(files[0], {"genre":"Jazz"}, db)
    lib.save_edits(files[1], {"genre":"../escape"}, db)
    plan = lib.organize(root, files, db)["plan"]
    assert len([p for p in plan if p["to"]]) == 1
    (root/"Jazz").mkdir()
    dst=root/"Jazz"/"0.wav"
    dst.write_bytes(b"existing")
    with pytest.raises(ValueError):
        lib.organize(root, files, db, plan)
    assert dst.read_bytes()==b"existing"
    assert all(p.exists() for p in files)
    assert not any(item["to"] for item in lib.organize(root, files, db)["plan"])


def test_duplicate_contents_only(library):
    root, files, db = library
    assert [sorted(group) for group in lib.duplicates(root)] == [["0.wav","1.wav"]]
    assert all(p.exists() for p in files)


def test_invalid_bulk_fields(library):
    root, files, db = library
    for fields in ({"title":"Same"}, {"genre":""}, {}, {"file":"../name"}):
        with pytest.raises(ValueError):
            lib.update_selection(root, files, db, "edit", fields=fields)



def test_playlist_lifecycle(library):
    root, files, db = library
    lib.update_selection(root, files, db, "add", "A")
    lib.update_selection(root, files, db, "add", "B")
    with pytest.raises(ValueError):
        lib.manage_playlist(root, db, "A", "B")
    lib.manage_playlist(root, db, "A", "C")
    assert lib.playlist_names(root, db) == ["B", "C"]
    lib.manage_playlist(root, db, "C")
    assert all(t["playlists"] == ["B"] for t in lib.scan(root, db))
    assert all(p.exists() for p in files)

