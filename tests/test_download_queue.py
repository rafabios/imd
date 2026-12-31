import sys
import time

import app_server as server


def wait_for(predicate):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.02)
    raise AssertionError(server.download_queue())


def test_queue_order_failure_duplicate_and_remove(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "TASKS", {})
    monkeypatch.setattr(server, "TASK_DIR", tmp_path / "tasks")
    monkeypatch.setattr(server, "IMPORT_DIR", tmp_path / "imports")
    monkeypatch.setattr(server, "IMPORTS", {})
    log = tmp_path / "order.txt"
    script = tmp_path / "worker.py"
    script.write_text("""
import sys,time
from pathlib import Path
name=sys.argv[-1] if '--audio-url' in sys.argv else 'list'
def record(event):
    with Path(sys.argv[1]).open('a') as f:
        print(name,event,file=f)
record('start')
time.sleep(.4)
record('end')
sys.exit(1 if name=='bad' else 0)
""")
    monkeypatch.setattr(server, "worker_command", lambda *args: [sys.executable, str(script), str(log), *args])

    def add(name):
        return server.start_audio_download_task(dict(audio_url="https://youtu.be/abcdefghijk",
            audio_destination=str(tmp_path), audio_name=name), queue_title=name)

    first = add("first")["task"]
    assert add("first")["duplicate"]
    assert not server.cancel_task(first["id"], queued_only=True)["ok"]
    removed = add("removed")["task"]
    bad = add("bad")["task"]
    server.start_rows_download_task([{"Musica":"test"}],
        {"list_format":"mp3","list_destination":str(tmp_path)}, queue_title="playlist")
    last = add("last")["task"]
    assert [t["progress"]["title"] for t in server.download_queue()["waiting"]] == ["removed","bad","playlist","last"]
    assert server.cancel_task(removed["id"], queued_only=True)["task"]["status"] == "canceled"
    wait_for(lambda: server.download_queue()["current"] is None)
    assert server.download_queue()["last"] == last["id"]
    assert server.task_payload(bad["id"])["task"]["status"] == "failed"
    assert log.read_text().splitlines() == [f"{name} {event}" for name in ("first","bad","list","last")
                                           for event in ("start","end")]



def test_cancel_running_advances_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "TASKS", {})
    monkeypatch.setattr(server, "TASK_DIR", tmp_path / "tasks")
    first = server.enqueue_download([sys.executable, "-c", "import time; time.sleep(12)"], "slow", "wav")
    task = server.TASKS[first["task"]["id"]]
    wait_for(lambda: task.process is not None)
    second = server.enqueue_download([sys.executable, "-c", "print('ok')"], "next", "mp3")
    assert second["task"]["status"] == "queued"
    server.cancel_task(task.id)
    wait_for(lambda: server.download_queue()["current"] is None)
    assert task.status == "canceled"
    assert server.TASKS[second["task"]["id"]].status == "succeeded"

