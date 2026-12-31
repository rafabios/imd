import json
import shutil
import sys
import threading
import uuid
import urllib.error
import urllib.request
from io import BytesIO
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import app_server


@pytest.fixture(autouse=True)
def isolate_app_storage(monkeypatch, tmp_path):
    app_server.TASKS.clear()
    app_server.IMPORTS.clear()
    monkeypatch.setattr(app_server, "TASK_DIR", tmp_path / "tasks")
    monkeypatch.setattr(app_server, "IMPORT_DIR", tmp_path / "imports")
    monkeypatch.setattr(app_server, "BACKUP_DIR", tmp_path / "backups")
    yield
    app_server.TASKS.clear()
    app_server.IMPORTS.clear()


def test_flatten_config_paths():
    data = {"audio": {"format": "mp3"}, "conversion": {"workers": 4}}

    assert app_server.flatten_config_paths(data) == ["audio.format", "conversion.workers"]


def test_dashboard_data_loads_current_config():
    data = app_server.load_dashboard_data()

    assert data["ok"] is True
    assert "config" in data
    assert "summary" in data
    assert data["validation"]["ok"] is True
    assert data["summary"]["conversion_workers"] == data["config"]["conversion"]["workers"]


def test_save_config_creates_backup(monkeypatch, tmp_path):
    config_path = tmp_path / "config.yaml"
    sample_path = tmp_path / "config.sample.yaml"
    backup_dir = tmp_path / "backups"
    shutil.copy2(app_server.CONFIG_FILE, config_path)
    shutil.copy2(app_server.SAMPLE_CONFIG_FILE, sample_path)

    monkeypatch.setattr(app_server, "CONFIG_FILE", config_path)
    monkeypatch.setattr(app_server, "SAMPLE_CONFIG_FILE", sample_path)
    monkeypatch.setattr(app_server, "BACKUP_DIR", backup_dir)

    config = app_server.read_yaml_file(config_path)
    config["conversion"]["workers"] = 2
    result = app_server.save_config(config)
    saved = app_server.read_yaml_file(config_path)

    assert result["ok"] is True
    assert saved["conversion"]["workers"] == 2
    assert len(list(backup_dir.glob("config_*.yaml"))) == 1


def test_save_config_normalizes_regular_google_sheet_link(monkeypatch, tmp_path):
    config_path = tmp_path / "config.yaml"
    sample_path = tmp_path / "config.sample.yaml"
    backup_dir = tmp_path / "backups"
    shutil.copy2(app_server.CONFIG_FILE, config_path)
    shutil.copy2(app_server.SAMPLE_CONFIG_FILE, sample_path)
    monkeypatch.setattr(app_server, "CONFIG_FILE", config_path)
    monkeypatch.setattr(app_server, "SAMPLE_CONFIG_FILE", sample_path)
    monkeypatch.setattr(app_server, "BACKUP_DIR", backup_dir)

    config = app_server.read_yaml_file(config_path)
    config["source"]["google_sheet_csv"] = "https://docs.google.com/spreadsheets/d/demo/edit#gid=42"

    result = app_server.save_config(config)
    saved = app_server.read_yaml_file(config_path)

    assert result["ok"] is True
    assert saved["source"]["google_sheet_csv"] == (
        "https://docs.google.com/spreadsheets/d/demo/export?format=csv&gid=42"
    )


def test_save_config_rejects_missing_fields(monkeypatch, tmp_path):
    config_path = tmp_path / "config.yaml"
    sample_path = tmp_path / "config.sample.yaml"
    shutil.copy2(app_server.CONFIG_FILE, config_path)
    shutil.copy2(app_server.SAMPLE_CONFIG_FILE, sample_path)

    monkeypatch.setattr(app_server, "CONFIG_FILE", config_path)
    monkeypatch.setattr(app_server, "SAMPLE_CONFIG_FILE", sample_path)
    monkeypatch.setattr(app_server, "BACKUP_DIR", tmp_path / "backups")

    config = app_server.read_yaml_file(config_path)
    del config["conversion"]["workers"]
    result = app_server.save_config(config)

    assert result["ok"] is False
    assert "conversion.workers" in result["validation"]["messages"][0]


def test_spotify_check_payload_returns_track_count(monkeypatch):
    import music_downloader

    def fake_fetch(url, force_refresh=False, write_cache=True):
        assert url == "https://open.spotify.com/playlist/abc"
        assert force_refresh is True
        assert write_cache is False
        return {
            "url": url,
            "name": "Minha Playlist",
            "entity_type": "playlist",
            "tracks": [
                {"artist": "Artist One", "title": "Track One"},
                {"artist": "Artist Two", "title": "Track Two"},
            ],
        }

    monkeypatch.setattr(music_downloader, "spotify_embed_fetch_collection", fake_fetch)

    result = app_server.spotify_check_payload("https://open.spotify.com/playlist/abc")

    assert result["ok"] is True
    assert result["name"] == "Minha Playlist"
    assert result["count"] == 2
    assert result["sample"][0]["title"] == "Track One"


def test_spotify_check_payload_rejects_empty_url():
    result = app_server.spotify_check_payload("")

    assert result["ok"] is False
    assert "Spotify" in result["error"]


def test_background_task_captures_logs():
    task = app_server.start_background_task(
        "test",
        [sys.executable, "-c", "print('hello from task')"],
    )

    for _ in range(50):
        snapshot = app_server.task_payload(task.id)["task"]
        if snapshot["status"] in ("succeeded", "failed"):
            break
        threading.Event().wait(0.1)

    payload = app_server.task_payload(task.id)
    assert payload["ok"] is True
    assert payload["task"]["status"] == "succeeded"
    assert "hello from task" in "\n".join(payload["task"]["logs"])


def test_worker_command_switches_when_packaged(monkeypatch):
    monkeypatch.setattr(app_server.sys, "frozen", True, raising=False)
    monkeypatch.setattr(app_server.sys, "executable", r"C:\IMD\IMD.exe")

    command = app_server.worker_command("--conversion-only")

    assert command == [r"C:\IMD\IMD.exe", "--worker", "--conversion-only"]


def test_analysis_worker_command_switches_when_packaged(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server.sys, "frozen", True, raising=False)
    monkeypatch.setattr(app_server.sys, "executable", r"C:\IMD\IMD.exe")

    command = app_server.analysis_worker_command(tmp_path / "music", tmp_path / "report.json")

    assert command == [
        r"C:\IMD\IMD.exe",
        "--analysis-worker",
        "--library",
        str(tmp_path / "music"),
        "--output",
        str(tmp_path / "report.json"),
    ]


def test_resource_root_uses_pyinstaller_meipass(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server.sys, "_MEIPASS", str(tmp_path), raising=False)

    assert app_server.resource_root_dir() == tmp_path.resolve()


def test_start_conversion_task_reuses_running_task(monkeypatch):
    task = app_server.BackgroundTask(
        id="running-task",
        kind="conversion",
        command=["python"],
        status="running",
        started_at="2099-01-01T00:00:00",
    )
    monkeypatch.setitem(app_server.TASKS, task.id, task)

    result = app_server.start_conversion_task()

    assert result["ok"] is False
    assert result["task"]["id"] == "running-task"


def test_start_download_task_builds_expected_command(monkeypatch):
    captured = {}

    def fake_start_background_task(kind, command):
        captured["kind"] = kind
        captured["command"] = command
        return app_server.BackgroundTask(id="download-task", kind=kind, command=command)

    monkeypatch.setattr(app_server, "start_background_task", fake_start_background_task)

    result = app_server.start_download_task(
        {
            "reescan_list": True,
            "dry_run": True,
            "only_row": "7",
            "only_url": "https://open.spotify.com/playlist/abc",
            "tagmusic": False,
        }
    )

    assert result["ok"] is True
    assert captured["kind"] == "download"
    assert "--reescan-list" in captured["command"]
    assert "--dry-run" in captured["command"]
    assert captured["command"][captured["command"].index("--only-row") + 1] == "7"
    assert captured["command"][captured["command"].index("--only-url") + 1] == "https://open.spotify.com/playlist/abc"
    assert "--no-tagmusic" in captured["command"]


def test_start_download_task_accepts_row_ranges(monkeypatch):
    captured = {}

    def fake_start_background_task(kind, command):
        captured["command"] = command
        return app_server.BackgroundTask(id="download-ranges", kind=kind, command=command)

    monkeypatch.setattr(app_server, "start_background_task", fake_start_background_task)

    result = app_server.start_download_task({"row_selection": "2,5,8-12"})

    assert result["ok"] is True
    assert captured["command"][captured["command"].index("--row-selection") + 1] == "2,5,8-12"
    assert "--only-row" not in captured["command"]


def test_start_download_task_rejects_invalid_row_ranges(monkeypatch):
    monkeypatch.setattr(
        app_server,
        "start_background_task",
        lambda *_: pytest.fail("Tarefa nao deve iniciar com selecao invalida."),
    )

    result = app_server.start_download_task({"row_selection": "8-3"})

    assert result["ok"] is False
    assert "invertido" in result["error"]


def test_start_tag_music_task_builds_standalone_tag_command(monkeypatch):
    captured = {}

    def fake_start_background_task(kind, command):
        captured["kind"] = kind
        captured["command"] = command
        return app_server.BackgroundTask(id="tag-task", kind=kind, command=command)

    monkeypatch.setattr(app_server, "start_background_task", fake_start_background_task)

    result = app_server.start_tag_music_task(force=False)

    assert result["ok"] is True
    assert captured["kind"] == "download"
    assert "--tagmusic" in captured["command"]
    assert "--no-tag-force" in captured["command"]


def test_start_music_analysis_task_builds_read_only_worker_command(monkeypatch, tmp_path):
    library = tmp_path / "music"
    library.mkdir()
    report = tmp_path / "analysis" / "report.json"
    captured = {}

    def fake_start_background_task(kind, command):
        captured["kind"] = kind
        captured["command"] = command
        return app_server.BackgroundTask(id="analysis-task", kind=kind, command=command)

    monkeypatch.setattr(app_server, "configured_music_dir", lambda: library)
    monkeypatch.setattr(app_server, "ANALYSIS_DIR", report.parent)
    monkeypatch.setattr(app_server, "ANALYSIS_REPORT_FILE", report)
    monkeypatch.setattr(app_server, "start_background_task", fake_start_background_task)

    result = app_server.start_music_analysis_task()

    assert result["ok"] is True
    assert captured["kind"] == "analysis"
    assert captured["command"][captured["command"].index("--library") + 1] == str(library)
    assert captured["command"][captured["command"].index("--output") + 1] == str(report)
    assert "--analyze" not in captured["command"]


def test_load_analysis_report_reclassifies_old_results(monkeypatch, tmp_path):
    report = tmp_path / "library-report.json"
    report.write_text(
        json.dumps(
            {
                "generated_at": "2026-08-12T17:00:00",
                "counts": {"total": 1, "good": 0, "medium": 0, "bad": 1, "errors": 0},
                "items": [
                    {
                        "file": "track.mp3",
                        "method_version": 1,
                        "rating": "bad",
                        "rating_label": "Ruim",
                        "score": 60,
                        "true_peak_dbtp": 3.0,
                        "integrated_lufs": -8.0,
                        "loudness_range_lu": 6.0,
                        "sample_rate_hz": 44100,
                        "bit_rate_bps": 320000,
                        "codec": "mp3",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(app_server, "ANALYSIS_REPORT_FILE", report)

    result = app_server.load_analysis_report()

    assert result["method_version"] == 2
    assert result["counts"] == {"total": 1, "good": 1, "medium": 0, "bad": 0, "errors": 0}
    assert result["items"][0]["rating"] == "good"
    assert result["items"][0]["method_version"] == 2


def test_analysis_progress_is_extracted_from_worker_logs():
    task = app_server.BackgroundTask(id="analysis-progress", kind="analysis", command=["python"])

    for line in (
        "Analise: arquivos=3",
        "Analisando [1/3]: one.mp3",
        "Resultado: Boa | score=95",
        "Analisando [2/3]: two.mp3",
        "Falha: two.mp3 | arquivo corrompido",
        "Analisando [3/3]: three.flac",
        "Resultado: Media | score=70",
        "Analise concluida: arquivos=3 | boas=1 | medias=1 | ruins=1 | falhas=1",
    ):
        app_server.update_task_progress_from_line(task, line)

    assert task.progress == {
        "total": 3,
        "processed": 3,
        "phase": "analysis",
        "good": 1,
        "medium": 1,
        "bad": 1,
        "errors": 1,
        "done": True,
    }


def test_analyze_uploaded_audio_uses_temporary_copy_and_removes_it(monkeypatch, tmp_path):
    import audio_analysis

    captured = {}

    def fake_analyze(path, display_name=""):
        captured["path"] = app_server.Path(path)
        captured["display_name"] = display_name
        assert captured["path"].is_file()
        return {"file": display_name, "rating": "good", "rating_label": "Boa", "score": 90}

    monkeypatch.setattr(app_server, "ANALYSIS_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(audio_analysis, "analyze_audio_file", fake_analyze)

    result = app_server.analyze_uploaded_audio("../Minha Musica.mp3", b"audio")

    assert result["ok"] is True
    assert result["result"]["file"] == "Minha Musica.mp3"
    assert captured["display_name"] == "Minha Musica.mp3"
    assert not captured["path"].exists()
    assert not list((tmp_path / "uploads").glob("*"))


def test_start_download_task_rejects_parallel_download(monkeypatch):
    task = app_server.BackgroundTask(
        id="running-download",
        kind="download",
        command=["python"],
        status="running",
        started_at="2099-01-01T00:00:00",
    )
    monkeypatch.setitem(app_server.TASKS, task.id, task)

    result = app_server.start_download_task({"dry_run": True})

    assert result["ok"] is False
    assert result["task"]["id"] == "running-download"


def test_pending_download_is_not_hidden_by_older_finished_task():
    app_server.TASKS["finished"] = app_server.BackgroundTask(
        id="finished",
        kind="download",
        command=["python"],
        status="succeeded",
        started_at="2099-01-01T00:00:00",
    )
    app_server.TASKS["pending"] = app_server.BackgroundTask(
        id="pending",
        kind="download",
        command=["python"],
        status="pending",
    )

    result = app_server.start_download_task({"dry_run": True})

    assert result["ok"] is False
    assert result["task"]["id"] == "pending"


def test_start_import_download_task_builds_input_file_command(monkeypatch, tmp_path):
    imported_csv = tmp_path / "import.csv"
    imported_csv.write_text("Artista,Musica,(opcional) Tag/Genero,Spotify Playlist (link)\nA,T,G,\n", encoding="utf-8")
    app_server.IMPORTS["abc"] = {"csv_path": str(imported_csv), "filename": "tracks.csv"}
    captured = {}

    def fake_start_background_task(kind, command):
        captured["kind"] = kind
        captured["command"] = command
        return app_server.BackgroundTask(id="import-download", kind=kind, command=command)

    monkeypatch.setattr(app_server, "start_background_task", fake_start_background_task)

    result = app_server.start_import_download_task("abc", {"dry_run": True, "reescan_list": False})

    assert result["ok"] is True
    assert captured["kind"] == "download"
    assert captured["command"][captured["command"].index("--input-file") + 1] == str(imported_csv)
    assert "--dry-run" in captured["command"]
    assert "--no-reescan-list" in captured["command"]


def test_start_rows_download_task_builds_import_file(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server, "IMPORT_DIR", tmp_path)
    captured = {}

    def fake_start_background_task(kind, command):
        captured["kind"] = kind
        captured["command"] = command
        return app_server.BackgroundTask(id="rows-download", kind=kind, command=command)

    monkeypatch.setattr(app_server, "start_background_task", fake_start_background_task)

    result = app_server.start_rows_download_task(
        [{"Artista": "A", "Musica": "T", "(opcional) Tag/Genero": "G"}],
        {"dry_run": True, "reescan_list": True},
    )

    assert result["ok"] is True
    csv_path = captured["command"][captured["command"].index("--input-file") + 1]
    assert app_server.Path(csv_path).exists()
    assert "--dry-run" in captured["command"]
    assert "--reescan-list" in captured["command"]


def test_task_persistence_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server, "TASK_DIR", tmp_path)
    task = app_server.BackgroundTask(id="persisted", kind="download", command=["python"], status="succeeded")
    task.logs.append("Resumo: linhas=2 | playlists=0 | artistas=0 | manuais=2 | novas=1 | existentes=0 | historico=0 | dry_run=0 | falhas=1 | ignoradas=0")
    app_server.update_task_progress_from_line(task, task.logs[-1])
    app_server.persist_task(task)
    app_server.TASKS.clear()
    app_server.load_persisted_tasks()

    loaded = app_server.TASKS["persisted"]
    assert loaded.status == "succeeded"
    assert loaded.progress["rows"] == 2
    assert loaded.progress["failed"] == 1


def test_load_persisted_running_task_marks_it_interrupted(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server, "TASK_DIR", tmp_path)
    task = app_server.BackgroundTask(
        id="abandoned",
        kind="download",
        command=["python"],
        status="running",
        started_at="2026-01-01T00:00:00",
    )
    app_server.persist_task(task)
    app_server.TASKS.clear()

    app_server.load_persisted_tasks()

    loaded = app_server.TASKS["abandoned"]
    assert loaded.status == "interrupted"
    assert loaded.finished_at
    assert "interrompida" in loaded.logs[-1]
    saved = json.loads((tmp_path / "abandoned.json").read_text(encoding="utf-8"))
    assert saved["status"] == "interrupted"


def test_cancel_task_persists_state_and_terminates_tree(monkeypatch):
    class FakeProcess:
        def poll(self):
            return None

    task = app_server.BackgroundTask(id="cancel-me", kind="download", command=["python"], status="running")
    task.process = FakeProcess()
    app_server.TASKS[task.id] = task
    terminated = []
    monkeypatch.setattr(app_server, "terminate_process_tree", lambda process: terminated.append(process))

    result = app_server.cancel_task(task.id)

    assert result["ok"] is True
    assert result["task"]["status"] == "canceling"
    assert terminated == [task.process]
    saved = json.loads(app_server.task_file(task.id).read_text(encoding="utf-8"))
    assert saved["status"] == "canceling"


def test_validate_rows_reports_issues():
    result = app_server.validate_rows(
        [
            {"Artista": "A", "Musica": "T", "(opcional) Tag/Genero": ""},
            {"Artista": "A", "Musica": "T", "(opcional) Tag/Genero": ""},
            {"Spotify Playlist (link)": "not spotify"},
            {},
        ]
    )

    assert result["ok"] is True
    assert result["counts"]["issues"] >= 4


def test_history_payload_reads_state_files(monkeypatch, tmp_path):
    config_path = tmp_path / "config.yaml"
    sample_path = tmp_path / "config.sample.yaml"
    shutil.copy2(app_server.CONFIG_FILE, config_path)
    shutil.copy2(app_server.SAMPLE_CONFIG_FILE, sample_path)
    config = app_server.read_yaml_file(config_path)
    config["paths"]["state_dir"] = str(tmp_path)
    app_server.write_yaml_file(config_path, config)
    (tmp_path / "erros.txt").write_text("erro 1\n", encoding="utf-8")
    (tmp_path / "baixados.txt").write_text("ok 1\n", encoding="utf-8")
    (tmp_path / "failed_items.jsonl").write_text('{"artist":"A","title":"T","genre":"G","error":"x"}\n', encoding="utf-8")
    monkeypatch.setattr(app_server, "CONFIG_FILE", config_path)
    monkeypatch.setattr(app_server, "SAMPLE_CONFIG_FILE", sample_path)

    payload = app_server.load_history_payload()

    assert payload["ok"] is True
    assert payload["files"]["erros"] == ["erro 1"]
    assert payload["files"]["baixados"] == ["ok 1"]
    assert payload["files"]["failed_items"]


def test_failure_lines_to_rows_extracts_download_queries():
    rows = app_server.failure_lines_to_rows(
        [
            "[2026-01-01] [YOUTUBE] File not found after download: Artist - Track :: error",
            "[2026-01-01] [YOUTUBE] Exception: Loose Query :: error",
        ]
    )

    assert rows == [{"Artista": "Artist", "Musica": "Track"}, {"Musica": "Loose Query"}]


def test_start_failure_retry_task(monkeypatch, tmp_path):
    config_path = tmp_path / "config.yaml"
    sample_path = tmp_path / "config.sample.yaml"
    shutil.copy2(app_server.CONFIG_FILE, config_path)
    shutil.copy2(app_server.SAMPLE_CONFIG_FILE, sample_path)
    config = app_server.read_yaml_file(config_path)
    config["paths"]["state_dir"] = str(tmp_path)
    app_server.write_yaml_file(config_path, config)
    (tmp_path / "failed_items.jsonl").write_text('{"artist":"A","title":"T","genre":"G","error":"boom"}\n', encoding="utf-8")
    monkeypatch.setattr(app_server, "CONFIG_FILE", config_path)
    monkeypatch.setattr(app_server, "SAMPLE_CONFIG_FILE", sample_path)
    monkeypatch.setattr(app_server, "IMPORT_DIR", tmp_path / "imports")
    captured = {}

    def fake_start_background_task(kind, command):
        captured["command"] = command
        return app_server.BackgroundTask(id="retry", kind=kind, command=command)

    monkeypatch.setattr(app_server, "start_background_task", fake_start_background_task)

    result = app_server.start_failure_retry_task({"dry_run": True})

    assert result["ok"] is True
    assert "--input-file" in captured["command"]


def test_environment_payload_contains_checks():
    payload = app_server.environment_payload()

    assert payload["ok"] is True
    assert any(check["name"] == "Python" for check in payload["checks"])


def test_open_music_folder_uses_configured_path(monkeypatch, tmp_path):
    config_path = tmp_path / "config.yaml"
    music_dir = tmp_path / "music"
    config = app_server.read_yaml_file(app_server.CONFIG_FILE)
    config["paths"]["music_dir"] = str(music_dir)
    app_server.write_yaml_file(config_path, config)
    opened = []

    monkeypatch.setattr(app_server, "CONFIG_FILE", config_path)
    monkeypatch.setattr(app_server.sys, "platform", "win32")
    monkeypatch.setattr(app_server.os, "startfile", lambda path: opened.append(path), raising=False)

    result = app_server.open_music_folder()

    assert result == {"ok": True, "path": str(music_dir.resolve())}
    assert music_dir.is_dir()
    assert opened == [str(music_dir.resolve())]


def test_http_health_endpoint():
    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/health"
        with urllib.request.urlopen(url, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert payload == {"ok": True, "app": "imd-insane-music-downloader"}


def test_http_rejects_external_post_origin():
    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/music-folder/open"
        request = urllib.request.Request(
            url,
            data=b"",
            headers={"Origin": "https://example.test"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(request, timeout=5)
        payload = json.loads(exc_info.value.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert exc_info.value.code == 403
    assert payload["ok"] is False


def test_http_config_post(monkeypatch, tmp_path):
    config_path = tmp_path / "config.yaml"
    sample_path = tmp_path / "config.sample.yaml"
    backup_dir = tmp_path / "backups"
    shutil.copy2(app_server.CONFIG_FILE, config_path)
    shutil.copy2(app_server.SAMPLE_CONFIG_FILE, sample_path)

    monkeypatch.setattr(app_server, "CONFIG_FILE", config_path)
    monkeypatch.setattr(app_server, "SAMPLE_CONFIG_FILE", sample_path)
    monkeypatch.setattr(app_server, "BACKUP_DIR", backup_dir)

    config = app_server.read_yaml_file(config_path)
    config["conversion"]["workers"] = 3

    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/config"
        body = json.dumps({"config": config}).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert payload["ok"] is True
    assert payload["config"]["conversion"]["workers"] == 3


def test_sheet_preview_from_configured_csv(monkeypatch, tmp_path):
    csv_path = tmp_path / "sheet.csv"
    csv_path.write_text(
        "Artista,Musica,(opcional) Tag/Genero,Spotify Playlist (link)\n"
        "Artist One,Track One,Prog,\n"
        ",,Fullon,https://open.spotify.com/playlist/abc\n"
        ",,Dark,https://open.spotify.com/artist/def\n",
        encoding="utf-8",
    )
    config_path = tmp_path / "config.yaml"
    sample_path = tmp_path / "config.sample.yaml"
    shutil.copy2(app_server.CONFIG_FILE, config_path)
    shutil.copy2(app_server.SAMPLE_CONFIG_FILE, sample_path)

    config = app_server.read_yaml_file(config_path)
    config["source"]["google_sheet_csv"] = str(csv_path)
    app_server.write_yaml_file(config_path, config)

    monkeypatch.setattr(app_server, "CONFIG_FILE", config_path)
    monkeypatch.setattr(app_server, "SAMPLE_CONFIG_FILE", sample_path)

    preview = app_server.load_sheet_preview()

    assert preview["ok"] is True
    assert preview["counts"]["total"] == 3
    assert preview["counts"]["manual"] == 1
    assert preview["counts"]["playlist"] == 1
    assert preview["counts"]["artist"] == 1
    assert preview["rows"][0]["artist"] == "Artist One"


def test_read_sheet_dataframe_uses_requests_for_http(monkeypatch):
    class FakeResponse:
        content = b"Artista,Musica\nA,T\n"
        encoding = "utf-8"

        def raise_for_status(self):
            return None

    calls = []

    def fake_get(url, timeout, verify, headers):
        calls.append((url, timeout, verify, headers["User-Agent"]))
        return FakeResponse()

    monkeypatch.setattr(app_server.requests, "get", fake_get)

    df = app_server.read_sheet_dataframe("https://example.test/sheet.csv", disable_ssl_verify=True)

    assert calls == [("https://example.test/sheet.csv", 30, False, "IMDLocal/0.1")]
    assert df.iloc[0]["Artista"] == "A"


def test_read_sheet_dataframe_normalizes_google_editor_url(monkeypatch):
    class FakeResponse:
        content = b"Artista,Musica\nA,T\n"
        encoding = "utf-8"

        def raise_for_status(self):
            return None

    calls = []
    monkeypatch.setattr(
        app_server.requests,
        "get",
        lambda url, **kwargs: calls.append(url) or FakeResponse(),
    )

    app_server.read_sheet_dataframe("https://docs.google.com/spreadsheets/d/demo/edit#gid=7")

    assert calls == ["https://docs.google.com/spreadsheets/d/demo/export?format=csv&gid=7"]


def test_parse_txt_import(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server, "IMPORT_DIR", tmp_path)
    result = app_server.parse_import_file(
        "tracks.txt",
        b"Artist One - Track One\nhttps://open.spotify.com/playlist/abc\nLoose Title\n",
    )

    assert result["ok"] is True
    assert result["counts"]["total"] == 3
    assert result["counts"]["manual"] == 2
    assert result["counts"]["playlist"] == 1
    assert result["rows"][0]["artist"] == "Artist One"
    assert result["rows"][0]["title"] == "Track One"
    assert app_server.Path(result["csv_path"]).exists()


def test_parse_csv_import(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server, "IMPORT_DIR", tmp_path)
    result = app_server.parse_import_file(
        "tracks.csv",
        "Artista,Musica,Genero\nA,T,G\n".encode("utf-8"),
    )

    assert result["ok"] is True
    assert result["rows"][0]["artist"] == "A"
    assert result["rows"][0]["title"] == "T"
    assert result["rows"][0]["genre"] == "G"
    assert app_server.Path(result["csv_path"]).exists()


def test_parse_xlsx_import(monkeypatch, tmp_path):
    monkeypatch.setattr(app_server, "IMPORT_DIR", tmp_path)
    workbook = BytesIO()
    app_server.pd.DataFrame([{"Artista": "A", "Musica": "T", "Genero": "G"}]).to_excel(
        workbook,
        index=False,
    )

    result = app_server.parse_import_file("tracks.xlsx", workbook.getvalue())

    assert result["ok"] is True
    assert result["rows"][0]["artist"] == "A"
    assert result["rows"][0]["title"] == "T"


def test_http_task_status_endpoint():
    task = app_server.start_background_task(
        "http-test",
        [sys.executable, "-c", "print('status endpoint')"],
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/tasks/{task.id}"
        with urllib.request.urlopen(url, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert payload["ok"] is True
    assert payload["task"]["id"] == task.id


def test_http_tasks_endpoint():
    app_server.TASKS["abc"] = app_server.BackgroundTask(id="abc", kind="download", command=["python"], status="succeeded")
    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/tasks"
        with urllib.request.urlopen(url, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert payload["ok"] is True
    assert payload["tasks"][0]["id"] == "abc"


def test_http_spotify_check_endpoint(monkeypatch):
    import music_downloader

    def fake_fetch(url, force_refresh=False, write_cache=True):
        return {
            "url": url,
            "name": "This Is Test",
            "entity_type": "playlist",
            "tracks": [{"artist": "A", "title": "T"}],
        }

    monkeypatch.setattr(music_downloader, "spotify_embed_fetch_collection", fake_fetch)
    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/spotify/check"
        request = urllib.request.Request(
            url,
            data=json.dumps({"url": "https://open.spotify.com/playlist/abc"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert payload["ok"] is True
    assert payload["name"] == "This Is Test"
    assert payload["count"] == 1


def test_http_tag_music_endpoint_starts_safe_fill_missing_mode(monkeypatch):
    calls = []

    def fake_start_tag_music_task(force=False):
        calls.append(force)
        return {
            "ok": True,
            "task": app_server.BackgroundTask(
                id="tag-http",
                kind="download",
                command=["python", "--tagmusic", "--no-tag-force"],
            ).snapshot(),
        }

    monkeypatch.setattr(app_server, "start_tag_music_task", fake_start_tag_music_task)
    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/tag-music/start"
        request = urllib.request.Request(
            url,
            data=json.dumps({"force": False}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert payload["ok"] is True
    assert payload["task"]["id"] == "tag-http"
    assert calls == [False]


def test_http_audio_analysis_upload_endpoint(monkeypatch):
    captured = {}

    def fake_analyze_uploaded_audio(filename, content):
        captured["filename"] = filename
        captured["content"] = content
        return {
            "ok": True,
            "result": {"file": filename, "rating": "good", "rating_label": "Boa", "score": 92},
        }

    monkeypatch.setattr(app_server, "analyze_uploaded_audio", fake_analyze_uploaded_audio)
    boundary = "----pytest-audio-" + uuid.uuid4().hex
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="track.mp3"\r\n'
        "Content-Type: audio/mpeg\r\n\r\n"
    ).encode("utf-8") + b"audio-bytes\r\n" + f"--{boundary}--\r\n".encode("utf-8")

    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/analysis/upload"
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert payload["ok"] is True
    assert payload["result"]["rating"] == "good"
    assert captured == {"filename": "track.mp3", "content": b"audio-bytes"}


def test_http_import_preview_endpoint():
    boundary = "----pytest-" + uuid.uuid4().hex
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="tracks.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n"
        "A - T\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")

    server = ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/import/preview"
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    finally:
        server.shutdown()
        server.server_close()

    assert payload["ok"] is True
    assert payload["rows"][0]["artist"] == "A"
    assert payload["rows"][0]["title"] == "T"


@pytest.mark.parametrize(("value", "provider"), [
    ("youtu.be/5MpyRhB83OE", "youtube"),
    ("https://youtube.com/shorts/5MpyRhB83OE", "youtube"),
    ("https://on.soundcloud.com/example", "soundcloud"),
])
def test_quick_download_dispatches_audio_links(monkeypatch, value, provider):
    monkeypatch.setattr(app_server, "read_yaml_file", lambda _: {"audio": {"format": "flac"}})
    monkeypatch.setattr(app_server, "start_audio_download_task", lambda options: options)

    result = app_server.start_quick_download(value)

    assert result == {
        "audio_provider": provider,
        "audio_url": value if value.startswith("https://") else f"https://{value}",
        "audio_format": "flac",
    }


@pytest.mark.parametrize("entity", ["track", "album", "playlist", "artist"])
def test_quick_download_canonicalizes_spotify_links(monkeypatch, entity):
    monkeypatch.setattr(app_server, "start_rows_download_task", lambda rows, options: (rows, options))
    spotify_id = "4PTG3Z6ehGkBFwjybzWkR8"
    result = app_server.start_quick_download(f"https://open.spotify.com/intl-pt/embed/{entity}/{spotify_id}?si=x")

    assert result == (
        [{"Spotify Playlist (link)": f"https://open.spotify.com/{entity}/{spotify_id}"}],
        {"tagmusic": False},
    )


@pytest.mark.parametrize(("value", "artist", "title"), [
    ("Life System", "", "Life System"),
    ("Astrix — Life System", "Astrix", "Life System"),
    ("AC/DC", "", "AC/DC"),
])
def test_quick_download_accepts_titles_with_optional_artist(monkeypatch, value, artist, title):
    monkeypatch.setattr(app_server, "start_rows_download_task", lambda rows, options: rows)
    assert app_server.start_quick_download(value) == [{"Artista": artist, "Musica": title}]


@pytest.mark.parametrize("value", [" ", "file:///tmp/song", "https://youtube.com.example/test", "https://open.spotify.com/show/example",
                                    "https://user@youtube.com/watch?v=5MpyRhB83OE", "https://[", "https://youtube.com:bad/watch", "song\nother"])
def test_quick_download_rejects_unsupported_input(monkeypatch, value):
    def unexpected(*args):
        pytest.fail("Invalid input should not start a task")
    monkeypatch.setattr(app_server, "start_rows_download_task", unexpected)
    monkeypatch.setattr(app_server, "start_audio_download_task", unexpected)
    assert app_server.start_quick_download(value)["ok"] is False


@pytest.mark.parametrize("url", ["file:///tmp/test", "https://youtube.com.evil.test/watch?v=abcdefghijk", "https://youtube.com/playlist?list=123", "https://youtube.com/@channel"])
def test_audio_link_rejects_non_video_sources(url):
    result = app_server.start_download_task({"audio_url": url})
    assert result["ok"] is False
    assert not app_server.TASKS


def test_audio_link_starts_independent_worker(monkeypatch, tmp_path):
    commands = []
    class Task:
        def snapshot(self):
            return {"id": "audio", "status": "pending"}
    monkeypatch.setattr(app_server, "start_background_task", lambda kind, command: commands.append((kind, command)) or Task())
    result = app_server.start_download_task({
        "audio_url": "https://youtu.be/abcdefghijk?list=ignored",
        "audio_format": "wav", "audio_destination": str(tmp_path / "Vozes"),
        "audio_name": "Minha fala", "audio_genre": "Entrevistas", "tagmusic": True,
    })
    assert result["ok"]
    kind, command = commands[0]
    assert kind == "download"
    assert command[command.index("--audio-url") + 1] == "https://www.youtube.com/watch?v=abcdefghijk"
    assert command[command.index("--audio-name") + 1] == "Minha fala"
    assert command[command.index("--audio-destination") + 1] == str(tmp_path / "Vozes" / "Entrevistas")
    assert "--tagmusic" not in command


def test_audio_link_rejects_invalid_format():
    assert not app_server.start_download_task({"audio_url": "https://youtu.be/abcdefghijk", "audio_format": "exe"})["ok"]


@pytest.mark.parametrize("genre", ["../escape", "..", "C:\\escape", "/Vozes", "Vozes/", "Vozes//Outra", "NUL", "CON.txt"])
def test_audio_category_rejects_invalid_folder(genre, tmp_path):
    result = app_server.start_audio_download_task({
        "audio_url": "https://youtu.be/abcdefghijk", "audio_genre": genre,
        "audio_destination": str(tmp_path),
    })
    assert result["ok"] is False
    assert not app_server.TASKS


def test_audio_category_accepts_nested_folders(tmp_path):
    command = app_server.start_audio_download_task({
        "audio_url": "https://youtu.be/abcdefghijk",
        "audio_genre": "Samples/Vozes/Femininas",
        "audio_destination": str(tmp_path),
    }, prepare_only=True)

    destination = command[command.index("--audio-destination") + 1]
    assert Path(destination) == tmp_path / "Samples" / "Vozes" / "Femininas"


@pytest.mark.parametrize("url", ["https://soundcloud.com/artist", "https://soundcloud.com/artist/sets/album", "https://soundcloud.com/artist/tracks", "https://soundcloud.com.evil.test/artist/song", "https://youtu.be/abcdefghijk", "file:///artist/song"])
def test_soundcloud_rejects_non_track_links(url):
    result = app_server.start_audio_download_task({"audio_provider": "soundcloud", "audio_url": url})
    assert not result["ok"]
    assert not app_server.TASKS


def test_soundcloud_download_preserves_track_and_category(monkeypatch, tmp_path):
    commands = []
    class Task:
        def snapshot(self):
            return {"id": "soundcloud", "status": "pending"}
    monkeypatch.setattr(app_server, "start_background_task", lambda kind, command: commands.append(command) or Task())
    result = app_server.start_download_task({
        "audio_provider": "soundcloud", "audio_url": "https://www.soundcloud.com/artist/my-track?si=tracking",
        "audio_destination": str(tmp_path), "audio_genre": "House", "audio_format": "mp3",
    })
    assert result["ok"]
    command = commands[0]
    assert command[command.index("--audio-url") + 1] == "https://soundcloud.com/artist/my-track"
    assert command[command.index("--audio-destination") + 1] == str(tmp_path / "House")
    assert command[command.index("--audio-format") + 1] == "mp3"


@pytest.mark.parametrize("target", ["https://soundcloud.com/artist/song", "https://example.com/track", "http://127.0.0.1/private"])
def test_soundcloud_short_link_validates_redirect(monkeypatch, target):
    calls = []
    class Response:
        status_code = 302
        headers = {"Location": target}
        def raise_for_status(self): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
    def get(url, **kwargs):
        calls.append(url)
        assert kwargs["allow_redirects"] is False
        return Response()
    monkeypatch.setattr(app_server.requests, "get", get)
    if target.startswith("https://soundcloud.com/"):
        assert app_server.resolve_soundcloud_link("https://on.soundcloud.com/abc") == target
    else:
        with pytest.raises(ValueError):
            app_server.resolve_soundcloud_link("https://on.soundcloud.com/abc")
    assert calls == ["https://on.soundcloud.com/abc"]


def test_soundcloud_short_link_timeout_is_friendly(monkeypatch):
    def timeout(*args, **kwargs): raise app_server.requests.Timeout("timeout")
    monkeypatch.setattr(app_server.requests, "get", timeout)
    result = app_server.start_audio_download_task({"audio_provider": "soundcloud", "audio_url": "https://on.soundcloud.com/abc"})
    assert result["ok"] is False
    assert not app_server.TASKS


def test_youtube_session_starts_separate_profile(monkeypatch, tmp_path):
    calls = []
    from unittest.mock import Mock
    process = Mock()
    process.poll.return_value = None
    monkeypatch.setattr(app_server, "YOUTUBE_WINDOW", None)
    monkeypatch.setattr(app_server, "youtube_session_dir", lambda: tmp_path / "profile")
    monkeypatch.setattr(app_server.shutil, "which", lambda name: "chrome")
    monkeypatch.setattr(app_server.subprocess, "Popen", lambda args, **kw: calls.append(args) or process)
    ticket = app_server.open_youtube_session()["ticket"]
    assert app_server.open_youtube_session()["ticket"] == ticket
    assert len(calls) == 1
    assert not app_server.youtube_window_status("invalid")["ok"]
    assert not app_server.youtube_window_status(ticket)["closed"]
    process.poll.return_value = 0
    assert app_server.youtube_window_status(ticket)["closed"]
    assert calls[0][1:] == [f"--user-data-dir={tmp_path / 'profile'}", "--profile-directory=Default",
                            "--no-first-run", "--no-default-browser-check", "--disable-background-mode", "--new-window",
                            "https://www.youtube.com/"]
    assert (tmp_path / "profile").is_dir()

def test_local_api_rejects_external_origin_and_host():
    import urllib.request
    server = app_server.ThreadingHTTPServer(("127.0.0.1", 0), app_server.AppHandler)
    thread = app_server.threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for headers in ({"Origin":"https://evil.example"},{"Host":"evil.example"},{"Sec-Fetch-Site":"cross-site"}):
            request=urllib.request.Request(f"http://127.0.0.1:{server.server_port}/api/config",headers=headers)
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(request)
            assert error.value.code==403
        request=urllib.request.Request(f"http://127.0.0.1:{server.server_port}/api/health")
        assert urllib.request.urlopen(request).status==200
    finally:
        server.shutdown()
        server.server_close()
