import sys
import time

import pytest

import app_server as server


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "TASKS", {})
    monkeypatch.setattr(server, "IMPORTS", {})
    monkeypatch.setattr(server, "TASK_DIR", tmp_path / "tasks")
    monkeypatch.setattr(server, "IMPORT_DIR", tmp_path / "imports")
    monkeypatch.setattr(server, "QUEUE_SETTINGS", dict(paused=True, notifications=False, order=[]))
    monkeypatch.setattr(server, "worker_command", lambda *args: [sys.executable, "-c", "print('done')", *args])


def add(folder, letter):
    return server.start_audio_download_task(dict(audio_url="https://youtu.be/"+letter*11,
        audio_destination=str(folder), audio_format="mp3"), queue_title=letter)


def test_restore_order_and_pause(tmp_path):
    first = add(tmp_path, "A")["task"]
    second = add(tmp_path, "B")["task"]
    third = server.start_rows_download_task([{"Musica":"Song"}],
        dict(list_format="wav",list_destination=str(tmp_path)),queue_title="List")["task"]
    ids = [third["id"],first["id"],second["id"]]
    with pytest.raises(ValueError):
        server.change_queue({"order":ids[1:]})
    server.change_queue({"order":ids,"notifications":True})
    server.TASKS.clear()
    server.IMPORTS.clear()
    server.QUEUE_SETTINGS.update(paused=False, order=[], notifications=False)
    server.load_persisted_tasks()
    queue = server.download_queue()
    assert queue["paused"] and queue["notifications"]
    assert [t["id"] for t in queue["waiting"]] == ids
    assert str(tmp_path) in server.TASKS[ids[0]].command
    assert str(tmp_path) in server.TASKS[ids[2]].command
    server.change_queue({"notifications":False,"paused":False})
    deadline = time.monotonic()+6
    while server.download_queue()["current"] and time.monotonic()<deadline:
        time.sleep(.02)
    assert [t.id for t in sorted(server.TASKS.values(),key=lambda t:t.started_at)] == ids
    assert all(t.status=="succeeded" for t in server.TASKS.values())


def test_interrupted_first_and_rebuild_command(tmp_path):
    a = add(tmp_path,"A")["task"]["id"]
    b = add(tmp_path,"B")["task"]["id"]
    server.change_queue({"order":[b,a]})
    task = server.TASKS[a]
    task.command=["obsolete"]
    task.status="running"
    server.persist_task(task)
    server.TASKS.clear()
    server.load_persisted_tasks()
    assert [t.id for t in server.waiting_downloads()] == [a,b]
    assert server.TASKS[a].command[0] == sys.executable


def test_existing_destination_and_format(tmp_path):
    path = tmp_path / "Renamed [AAAAAAAAAAA].mp3"
    path.write_bytes(b"audio")
    assert add(tmp_path,"A")["existing"] == path.name
    assert not server.TASKS
    assert add(tmp_path / "Elsewhere","A")["task"]["status"]=="queued"
    path.rename(path.with_suffix(".wav"))
    assert add(tmp_path,"A")["task"]["status"]=="queued"


def test_soundcloud_saved_output(tmp_path):
    options = dict(audio_provider="soundcloud", audio_url="https://soundcloud.com/a/b",
                   audio_destination=str(tmp_path),audio_format="wav")
    result = server.start_audio_download_task(options,queue_title="Song")
    task = server.TASKS[result["task"]["id"]]
    path = tmp_path / "Song [123].wav"
    path.write_bytes(b"audio")
    task.progress["output"]=str(path)
    task.status="succeeded"
    assert server.start_audio_download_task(options,queue_title="Song")["existing"] == path.name
    path.unlink()
    assert server.start_audio_download_task(options,queue_title="Song")["task"]["status"]=="queued"


def test_pause_finishes_current(tmp_path,monkeypatch):
    server.change_queue({"paused":False})
    monkeypatch.setattr(server, "worker_command",lambda *args:[sys.executable,"-c","import time;time.sleep(.5)",*args])
    a=add(tmp_path,"A")["task"]["id"]
    b=add(tmp_path,"B")["task"]["id"]
    server.change_queue({"paused":True})
    deadline=time.monotonic()+5
    while server.download_queue()["current"] and time.monotonic()<deadline:
        time.sleep(.02)
    assert server.TASKS[a].status=="succeeded"
    assert server.TASKS[b].status=="queued"


@pytest.mark.skipif(sys.platform!="win32",reason="Windows only")
def test_notification_does_not_interpolate_title(monkeypatch):
    calls=[]
    monkeypatch.setattr(server.subprocess,"Popen",lambda command,**kwargs:calls.append((command,kwargs)))
    title="Test ' $name"
    server.notify_download(title)
    command,options=calls[0]
    assert title not in command[-1]
    assert options["env"]["IMD_NOTICE"].endswith(title)
    assert options["creationflags"]==server.subprocess.CREATE_NO_WINDOW

