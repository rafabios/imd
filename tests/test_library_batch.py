import threading
import time

import app_server as server
import imd_library
import imd_v2


def test_server_batch_cancel_resume_and_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "TASKS", {})
    monkeypatch.setattr(server, "TASK_DIR", tmp_path / "tasks")
    monkeypatch.setattr(server, "configured_music_dir", lambda: tmp_path)
    monkeypatch.setattr(imd_library, "database_path", lambda: tmp_path / "db.sqlite")
    for name in ("first.wav", "second.wav", "broken.wav"):
        (tmp_path / name).write_bytes(b"test")
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def compute(path):
        calls.append(path.name)
        entered.set()
        assert release.wait(5)
        if len(calls) == 2:
            raise ValueError("invalid audio")
        return {"bpm": 120}

    def finished():
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            task = server.latest_batch()["task"]
            if task["finished_at"]:
                return task
            time.sleep(.01)
        raise AssertionError("Batch did not finish")

    monkeypatch.setattr(imd_v2, "full_analysis", compute)
    task_id = server.start_library_batch()["task"]["id"]
    try:
        assert entered.wait(5)
        assert server.start_library_batch()["task"]["id"] == task_id
        assert server.task_payload(task_id)["task"]["status"] == "running"
        assert server.cancel_task(task_id)["task"]["status"] == "canceling"
    finally:
        release.set()
    assert finished()["status"] == "canceled"
    assert len(calls) == 1
    server.start_library_batch()
    result = finished()
    assert result["progress"] == dict(processed=2, total=2, skipped=1, failed=1, current="")
    assert calls[1] in result["logs"][0]
    server.start_library_batch()
    assert finished()["progress"]["skipped"] == 2
    assert calls[3] == calls[1]
    server.TASKS.clear()
    server.load_persisted_tasks()
    assert server.latest_batch()["task"]["status"] == "succeeded"


def test_resume_after_restart_skips_completed_tracks(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "TASKS", {})
    monkeypatch.setattr(server, "TASK_DIR", tmp_path / "tasks")
    monkeypatch.setattr(server, "configured_music_dir", lambda: tmp_path)
    db = tmp_path / "library.db"
    monkeypatch.setattr(imd_library, "database_path", lambda: db)
    done, todo = tmp_path / "done.wav", tmp_path / "todo.wav"
    for path in (done, todo):
        path.write_bytes(b"sample")
    imd_library.saved_analysis(done, db, lambda path: {"bpm": 110})
    old = server.BackgroundTask(id="old", kind=server.V2_BATCH, command=[], status="running",
                                started_at="2025-01-01T10:00:00",
                                progress=dict(total=2, processed=1, failed=0))
    server.persist_task(old)
    server.load_persisted_tasks()
    assert server.latest_batch()["task"]["status"] == "interrupted"
    calls = []
    monkeypatch.setattr(imd_v2, "full_analysis", lambda path: calls.append(path) or {"bpm": 130})
    resumed = server.BackgroundTask(id="resumed", kind=server.V2_BATCH, command=[])
    server.run_library_batch(resumed, tmp_path)
    assert calls == [todo]
    assert resumed.status == "succeeded"
    assert resumed.progress["processed"] == resumed.progress["skipped"] == 1
    assert server.task_payload("old")["task"]["status"] == "interrupted"
