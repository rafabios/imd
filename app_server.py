import argparse
import copy
import csv
import json
import mimetypes
import os
import re
import signal
import shutil
import ssl
import subprocess
import sys
import threading
import uuid
from email.parser import BytesParser
from email.policy import default as email_policy
from io import BytesIO, StringIO
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import urlparse, parse_qs, urljoin
import urllib.request
import urllib.error

import yaml
import pandas as pd
import requests

from google_sheets import normalize_google_sheet_csv_url
from imd_paths import frozen_app_data_dir, youtube_session_dir
from row_selection import parse_row_selection


def app_root_dir() -> Path:
    if getattr(sys, "frozen", False):
        return frozen_app_data_dir(sys.executable)
    return Path(__file__).resolve().parent


def resource_root_dir() -> Path:
    bundle_dir = getattr(sys, "_MEIPASS", None)
    if bundle_dir:
        return Path(str(bundle_dir)).resolve()
    return app_root_dir()


ROOT_DIR = app_root_dir()
RESOURCE_DIR = resource_root_dir()
WEB_DIR = RESOURCE_DIR / "web"
CONFIG_FILE = ROOT_DIR / "config.yaml"
SAMPLE_CONFIG_FILE = RESOURCE_DIR / "config.sample.yaml"
BACKUP_DIR = ROOT_DIR / "config_backups"
SCRIPT_FILE = ROOT_DIR / "music_downloader.py"
ANALYSIS_SCRIPT_FILE = ROOT_DIR / "audio_analysis.py"
IMPORT_DIR = ROOT_DIR / "imports"
TASK_DIR = ROOT_DIR / "tasks"
ANALYSIS_DIR = ROOT_DIR / "analysis"
ANALYSIS_REPORT_FILE = ANALYSIS_DIR / "library-report.json"
ANALYSIS_UPLOAD_DIR = ANALYSIS_DIR / "uploads"
TASK_LOCK = threading.RLock()
TASKS: Dict[str, "BackgroundTask"] = {}
IMPORTS: Dict[str, Dict[str, Any]] = {}
QUEUE_SETTINGS = {"paused": False, "notifications": False, "order": []}
ACTIVE_TASK_STATUSES = {"pending", "running", "canceling"}
MAX_JSON_BODY_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BODY_BYTES = 25 * 1024 * 1024
MAX_AUDIO_UPLOAD_FILE_BYTES = 100 * 1024 * 1024
MAX_AUDIO_UPLOAD_BODY_BYTES = MAX_AUDIO_UPLOAD_FILE_BYTES + 1024 * 1024


def worker_command(*args: str) -> List[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker", *args]
    return [sys.executable, str(SCRIPT_FILE), *args]


def analysis_worker_command(library: Path, output: Path) -> List[str]:
    args = ["--library", str(library), "--output", str(output)]
    if getattr(sys, "frozen", False):
        return [sys.executable, "--analysis-worker", *args]
    return [sys.executable, str(ANALYSIS_SCRIPT_FILE), *args]


@dataclass
class BackgroundTask:
    id: str
    kind: str
    command: List[str]
    status: str = "pending"
    returncode: int | None = None
    started_at: str | None = None
    finished_at: str | None = None
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=1200))
    progress: Dict[str, Any] = field(default_factory=dict)
    process: subprocess.Popen | None = None

    def snapshot(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "returncode": self.returncode,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "logs": list(self.logs),
            "progress": self.progress.copy(),
        }

    @classmethod
    def from_snapshot(cls, data: Dict[str, Any]) -> "BackgroundTask":
        task = cls(
            id=str(data.get("id")),
            kind=str(data.get("kind") or "unknown"),
            command=[str(x) for x in data.get("command") or []],
            status=str(data.get("status") or "unknown"),
            returncode=data.get("returncode"),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
        )
        task.logs.extend(str(x) for x in data.get("logs") or [])
        task.progress = data.get("progress") or {}
        return task


def read_yaml_file(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} precisa conter um mapa de configuracao.")
    return data


def write_yaml_file(path: Path, data: Dict[str, Any]) -> None:
    tmp_path = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=False, default_flow_style=False)
    tmp_path.replace(path)


def flatten_config_paths(data: Dict[str, Any], prefix: str = "") -> List[str]:
    paths: List[str] = []
    for key, value in data.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            paths.extend(flatten_config_paths(value, dotted))
        else:
            paths.append(dotted)
    return paths


def validate_config_data(config: Dict[str, Any], sample: Dict[str, Any]) -> Tuple[bool, List[str]]:
    messages: List[str] = []
    deprecated_paths = {
        "spotify.credentials_file",
        "spotify.client_id",
        "spotify.client_secret",
        "spotify.artist_mode",
        "spotify.artist_market",
        "spotify.artist_album_groups",
        "spotify.artist_max_albums",
        "spotify.artist_max_tracks",
    }
    config_paths = set(flatten_config_paths(config))
    sample_paths = set(flatten_config_paths(sample))
    missing_in_config = sorted(sample_paths - config_paths)
    missing_in_sample = sorted((config_paths - sample_paths) - deprecated_paths)

    if missing_in_config:
        messages.append("Campos ausentes no config.yaml: " + ", ".join(missing_in_config))
    if missing_in_sample:
        messages.append("Campos ausentes no config.sample.yaml: " + ", ".join(missing_in_sample))
    if not messages:
        messages.append("Config carregado com sucesso.")
    return not missing_in_config and not missing_in_sample, messages


def validate_config_files() -> Tuple[bool, List[str]]:
    try:
        config = read_yaml_file(CONFIG_FILE)
    except Exception as e:
        return False, [f"config.yaml invalido: {e}"]

    try:
        sample = read_yaml_file(SAMPLE_CONFIG_FILE)
    except Exception as e:
        return False, [f"config.sample.yaml invalido: {e}"]

    return validate_config_data(config, sample)


def backup_config_file() -> Path:
    BACKUP_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = BACKUP_DIR / f"config_{stamp}.yaml"
    shutil.copy2(CONFIG_FILE, backup_path)
    return backup_path


def save_config(config: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(config, dict):
        raise ValueError("Config recebido precisa ser um objeto.")
    normalized_config = copy.deepcopy(config)
    source = normalized_config.get("source")
    if isinstance(source, dict) and "google_sheet_csv" in source:
        source["google_sheet_csv"] = normalize_google_sheet_csv_url(source.get("google_sheet_csv"))
    sample = read_yaml_file(SAMPLE_CONFIG_FILE)
    valid, messages = validate_config_data(normalized_config, sample)
    if not valid:
        return {"ok": False, "validation": {"ok": False, "messages": messages}}

    backup_path = backup_config_file()
    write_yaml_file(CONFIG_FILE, normalized_config)
    data = load_dashboard_data()
    data["backup"] = str(backup_path)
    return data


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def task_file(task_id: str) -> Path:
    return TASK_DIR / f"{task_id}.json"


def persist_task(task: BackgroundTask) -> None:
    TASK_DIR.mkdir(exist_ok=True)
    payload = task.snapshot()
    payload["command"] = task.command
    destination = task_file(task.id)
    tmp_path = destination.with_name(destination.name + f".{uuid.uuid4().hex}.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(destination)


def save_queue_settings():
    TASK_DIR.mkdir(exist_ok=True)
    path = TASK_DIR / "downloads.state"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(QUEUE_SETTINGS), encoding="utf-8")
    tmp.replace(path)


def waiting_downloads():
    order = {key: i for i, key in enumerate(QUEUE_SETTINGS["order"])}
    return sorted((t for t in TASKS.values() if t.kind == "download" and t.status == "queued"),
                  key=lambda t: (order.get(t.id, len(order)), t.started_at or ""))


def change_queue(payload):
    with TASK_LOCK:
        if "order" in payload:
            order = payload["order"]
            ids = [t.id for t in waiting_downloads()]
            if not isinstance(order, list) or not all(isinstance(x, str) for x in order) or sorted(order) != sorted(ids):
                raise ValueError("A fila mudou. Confira a nova ordem.")
        for key in ("paused", "notifications"):
            if key in payload and not isinstance(payload[key], bool):
                raise ValueError("Opção inválida.")
        previous = QUEUE_SETTINGS.copy()
        QUEUE_SETTINGS.update({key: payload[key] for key in previous if key in payload})
        try:
            save_queue_settings()
        except OSError:
            QUEUE_SETTINGS.update(previous)
            raise
        advance_download_queue()
        return {"ok": True}


def restore_download(task):
    # Rebuild from structured data, never execute the command stored in a log.
    if task.kind != "download" or task.status not in ("queued", "pending", "running"):
        return False
    audio = task.progress.get("audio")
    try:
        if audio:
            if not str(audio["audio_url"]).startswith(("https://www.youtube.com/watch?v=", "https://soundcloud.com/")):
                return False
            command = start_audio_download_task(audio, prepare_only=True)
        else:
            spec = task.progress.get("list_spec") or {}
            import_id = str(uuid.UUID(spec["id"]))
            if not (IMPORT_DIR / f"{import_id}.csv").is_file():
                return False
            command = start_import_download_task(import_id, spec["options"], prepare_only=True)
        if not isinstance(command, list):
            return False
    except (ValueError, TypeError, KeyError, OSError, RuntimeError):
        return False
    task.command = command
    task.status = "queued"
    task.logs.clear()
    task.progress = {key: task.progress[key] for key in ("audio", "title", "format", "list_spec") if key in task.progress}
    return True


def load_persisted_tasks() -> None:
    if not TASK_DIR.exists():
        return
    recovered: List[BackgroundTask] = []
    resumed = []
    with TASK_LOCK:
        try:
            settings = json.loads((TASK_DIR / "downloads.state").read_text(encoding="utf-8"))
            saved_order = settings.get("order")
            if isinstance(saved_order, list) and all(isinstance(x, str) for x in saved_order):
                QUEUE_SETTINGS.update(order=saved_order, paused=settings.get("paused") is True,
                                      notifications=settings.get("notifications") is True)
        except (OSError, ValueError, AttributeError):
            pass
        for path in TASK_DIR.glob("*.json"):
            try:
                task = BackgroundTask.from_snapshot(json.loads(path.read_text(encoding="utf-8")))
                old_status = task.status
                if restore_download(task):
                    if old_status != "queued":
                        resumed.append(task.id)
                    recovered.append(task)
                elif task.status in ACTIVE_TASK_STATUSES or task.status == "queued":
                    task.status = "interrupted"
                    task.finished_at = task.finished_at or now_iso()
                    task.logs.append("Tarefa interrompida porque o aplicativo foi encerrado.")
                    recovered.append(task)
                TASKS.setdefault(task.id, task)
            except Exception:
                continue
        if waiting_downloads():
            QUEUE_SETTINGS["paused"] = True
            QUEUE_SETTINGS["order"] = resumed + [t.id for t in waiting_downloads() if t.id not in resumed]
            save_queue_settings()
    for task in recovered:
        persist_task(task)


def update_task_progress_from_line(task: BackgroundTask, line: str) -> None:
    if task.kind == "analysis" and "Analise: arquivos=" in line:
        match = re.search(r"arquivos=(\d+)", line)
        if match:
            task.progress.update({"total": int(match.group(1)), "processed": 0, "phase": "analysis"})
    if task.kind == "analysis" and line.startswith("Analisando ["):
        match = re.search(r"\[(\d+)/(\d+)\]", line)
        if match:
            task.progress.update({"processed": int(match.group(1)) - 1, "total": int(match.group(2))})
    if task.kind == "analysis" and (line.startswith("Resultado:") or line.startswith("Falha:")):
        task.progress["processed"] = min(
            int(task.progress.get("total") or 0),
            int(task.progress.get("processed") or 0) + 1,
        )
    if task.kind == "analysis" and "Analise concluida:" in line:
        for key, label in (("total", "arquivos"), ("good", "boas"), ("medium", "medias"), ("bad", "ruins"), ("errors", "falhas")):
            match = re.search(label + r"=(\d+)", line)
            if match:
                task.progress[key] = int(match.group(1))
        task.progress["processed"] = task.progress.get("total", 0)
        task.progress["done"] = True
    if "Conversao:" in line and "arquivos=" in line:
        match = re.search(r"arquivos=(\d+)", line)
        if match:
            task.progress["total"] = int(match.group(1))
            task.progress["phase"] = "conversion"
    if "Conversao concluida:" in line:
        for key, label in (("converted", "convertidos"), ("existing", "existentes"), ("dry_run", "dry_run"), ("failed", "falhas")):
            match = re.search(label + r"=(\d+)", line)
            if match:
                task.progress[key] = int(match.group(1))
        task.progress["done"] = True
    if "Resumo:" in line:
        for key, label in (("rows", "linhas"), ("playlists", "playlists"), ("artists", "artistas"), ("new", "novas"),
                           ("existing", "existentes"), ("history", "historico"), ("failed", "falhas")):
            match = re.search(label + r"=(\d+)", line)
            if match:
                task.progress[key] = int(match.group(1))
        task.progress["done"] = True


def start_background_task(kind: str, command: List[str]) -> BackgroundTask:
    task = BackgroundTask(id=str(uuid.uuid4()), kind=kind, command=command)
    with TASK_LOCK:
        TASKS[task.id] = task
    persist_task(task)

    thread = threading.Thread(target=run_background_task, args=(task,), daemon=True)
    thread.start()
    return task


def notify_download(title):
    # NotifyIcon works without a Start Menu shortcut, including local builds.
    script = """
Add-Type -AssemblyName System.Windows.Forms
$icon = New-Object System.Windows.Forms.NotifyIcon
try {
    $icon.Icon = [System.Drawing.SystemIcons]::Information
    $icon.Visible = $true
    $icon.ShowBalloonTip(5000, 'IMD', $env:IMD_NOTICE, [System.Windows.Forms.ToolTipIcon]::Info)
    Start-Sleep -Seconds 6
} finally { $icon.Dispose() }
"""
    try:
        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                         env={**os.environ, "IMD_NOTICE": "Download concluído: " + title[:180]},
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    except (KeyError, OSError, ValueError):
        pass


def existing_audio(audio):
    if not audio:
        return None
    folder = Path(audio["audio_destination"]).expanduser().resolve()
    url = audio["audio_url"]
    ext = "." + audio["audio_format"]
    try:
        if audio["audio_provider"] == "youtube":
            video_id = parse_qs(urlparse(url).query)["v"][0]
            suffix = f" [{video_id}]"
            for path in folder.iterdir():
                if path.stem.endswith(suffix) and path.suffix.lower() == ext and path.is_file() and path.stat().st_size:
                    return path
        # SoundCloud links use slugs, while filenames contain numeric IDs.
        matches = []
        with TASK_LOCK:
            for task in TASKS.values():
                if task.kind != "download" or task.status != "succeeded":
                    continue
                if (task.progress.get("audio") or {}).get("audio_url") != url and url not in task.command:
                    continue
                if task.progress.get("output"):
                    matches.append(task.progress["output"])
                else:
                    matches.extend(line.removeprefix("Áudio salvo: ").strip()
                                   for line in task.logs if line.startswith("Áudio salvo: "))
        for name in matches:
            path = Path(name)
            if path.parent.resolve() == folder and path.suffix.lower() == ext and path.is_file() and path.stat().st_size:
                return path
    except (OSError, ValueError, KeyError):
        return None
    return None


def run_background_task(task: BackgroundTask) -> None:
    try:
        with TASK_LOCK:
            if task.status == "canceling":
                task.status = "canceled"
                return
            task.status = "running"
            task.started_at = datetime.now().isoformat(timespec="microseconds")
            task.logs.append("Iniciando tarefa: " + " ".join(task.command))
            persist_task(task)
        existing = existing_audio(task.progress.get("audio"))
        if existing:
            with TASK_LOCK:
                task.progress.update(output=str(existing), existing=1)
                task.logs.append(f"Já salvo: {existing}")
            task.returncode = 0
            return
        process = subprocess.Popen(
            task.command,
            cwd=ROOT_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
            start_new_session=sys.platform != "win32",
        )
        with TASK_LOCK:
            task.process = process
            canceled = task.status == "canceling"
        if canceled:
            terminate_process_tree(process)
        assert process.stdout is not None
        for line in process.stdout:
            clean_line = line.rstrip()
            with TASK_LOCK:
                task.logs.append(clean_line)
                if task.progress.get("audio") and clean_line.startswith("Áudio salvo: "):
                    task.progress["output"] = clean_line.removeprefix("Áudio salvo: ").strip()
                update_task_progress_from_line(task, clean_line)
                persist_task(task)
        task.returncode = process.wait()
    except Exception as e:
        if task.process and task.process.poll() is None:
            terminate_process_tree(task.process)
            task.process.wait()
        task.logs.append(f"Falha ao executar tarefa: {e}")
    finally:
        with TASK_LOCK:
            if task.status in ("canceling", "canceled"):
                task.status = "canceled"
            elif task.returncode == 0:
                task.status = "succeeded"
            else:
                task.status = "failed"
                task.logs.append(f"Tarefa terminou com codigo {task.returncode}.")
            task.finished_at = datetime.now().isoformat(timespec="microseconds")
            task.process = None
            try:
                persist_task(task)
            finally:
                if task.kind == "download":
                    advance_download_queue()
        if (sys.platform == "win32" and QUEUE_SETTINGS["notifications"] and task.kind == "download"
                and task.status == "succeeded" and task.progress.get("title")
                and not task.progress.get("failed") and (task.progress.get("new") or not task.progress.get("existing"))):
            notify_download(task.progress["title"])


def advance_download_queue():
    # Caller holds TASK_LOCK. Reserve the slot before launching the thread.
    if QUEUE_SETTINGS["paused"] or active_task("download"):
        return
    for task in waiting_downloads():
        task.status = "pending"
        try:
            threading.Thread(target=run_background_task, args=(task,), daemon=True).start()
            return
        except RuntimeError as exc:
            task.status = "failed"
            task.finished_at = now_iso()
            task.logs.append(str(exc))
            persist_task(task)


def enqueue_download(command, title, fmt, audio=None, list_spec=None):
    existing = existing_audio(audio)
    if existing:
        return {"ok": True, "existing": existing.name}
    with TASK_LOCK:
        for other in TASKS.values():
            if (other.kind == "download" and other.status in {"queued", "pending", "running"}
                    and other.command == command):
                return {"ok": True, "task": other.snapshot(), "duplicate": True}
        task = BackgroundTask(id=str(uuid.uuid4()), kind="download", command=command, status="queued",
                              started_at=datetime.now().isoformat(timespec="microseconds"),
                              progress={"title": str(title)[:300], "format": fmt.upper()})
        if audio:
            task.progress["audio"] = audio
        if list_spec:
            task.progress["list_spec"] = list_spec
        persist_task(task)
        TASKS[task.id] = task
        advance_download_queue()
        return {"ok": True, "task": task.snapshot()}


def download_queue():
    with TASK_LOCK:
        current = active_task("download")
        waiting = [t.snapshot() for t in waiting_downloads()]
        last = max((t for t in TASKS.values() if t.kind == "download" and t.finished_at),
                   key=lambda t: t.finished_at, default=None)
        return {"ok": True, "current": current.snapshot() if current else None, "waiting": waiting,
                "paused": QUEUE_SETTINGS["paused"], "notifications": QUEUE_SETTINGS["notifications"],
                "windows": sys.platform == "win32", "last": last.id if last else None}


def latest_task(kind: str) -> BackgroundTask | None:
    with TASK_LOCK:
        matching = [task for task in TASKS.values() if task.kind == kind]
    if not matching:
        return None
    return sorted(matching, key=lambda task: task.started_at or "", reverse=True)[0]


def active_task(kind: str) -> BackgroundTask | None:
    with TASK_LOCK:
        return next(
            (task for task in TASKS.values() if task.kind == kind and task.status in ACTIVE_TASK_STATUSES),
            None,
        )


def all_tasks_payload() -> Dict[str, Any]:
    with TASK_LOCK:
        tasks = [task.snapshot() for task in TASKS.values()]
    tasks.sort(key=lambda task: task.get("started_at") or "", reverse=True)
    return {"ok": True, "tasks": tasks}


def config_state_dir() -> Path:
    config = read_yaml_file(CONFIG_FILE)
    paths = config.get("paths", {}) if isinstance(config.get("paths"), dict) else {}
    return Path(str(paths.get("state_dir") or ROOT_DIR))


def read_text_lines(path: Path, limit: int = 300) -> List[str]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines[-limit:]


def load_history_payload() -> Dict[str, Any]:
    state_dir = config_state_dir()
    files = {
        "baixados": state_dir / "baixados.txt",
        "erros": state_dir / "erros.txt",
        "failed_items": state_dir / "failed_items.jsonl",
        "tracks": state_dir / "tracks_history.txt",
        "spotify": state_dir / "spotify_history.txt",
        "files": state_dir / "files_history.txt",
    }
    data = {name: read_text_lines(path) for name, path in files.items()}
    return {
        "ok": True,
        "state_dir": str(state_dir),
        "counts": {name: len(lines) for name, lines in data.items()},
        "files": data,
    }


def failure_lines_to_rows(lines: List[str]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for line in lines:
        text = line.split("] ", 1)[1] if "] " in line else line
        candidate = ""
        for marker in ("File not found after download:", "Exception:", "Post-process exception:"):
            if marker in text:
                candidate = text.split(marker, 1)[1].split("::", 1)[0].strip()
                break
        if not candidate:
            continue
        if " - " in candidate:
            artist, title = candidate.split(" - ", 1)
            rows.append({"Artista": artist.strip(), "Musica": title.strip()})
        else:
            rows.append({"Musica": candidate})

    unique: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        key = f"{row.get('Artista', '')}|{row.get('Musica', '')}".lower()
        unique[key] = row
    return list(unique.values())


def environment_payload() -> Dict[str, Any]:
    try:
        from audio_analysis import resolve_media_binary

        ffmpeg_path = resolve_media_binary("ffmpeg")
        ffprobe_path = resolve_media_binary("ffprobe")
    except Exception:
        ffmpeg_path = shutil.which("ffmpeg") or ""
        ffprobe_path = shutil.which("ffprobe") or ""
    config = read_yaml_file(CONFIG_FILE)
    paths = config.get("paths", {}) if isinstance(config.get("paths"), dict) else {}
    source = config.get("source", {}) if isinstance(config.get("source"), dict) else {}
    checks = [
        {"name": "Python", "ok": True, "detail": sys.version.split()[0]},
        {"name": "ffmpeg", "ok": bool(ffmpeg_path), "detail": ffmpeg_path or "nao encontrado"},
        {"name": "ffprobe", "ok": bool(ffprobe_path), "detail": ffprobe_path or "nao encontrado"},
        {"name": "yt-dlp", "ok": True, "detail": "importado"},
        {"name": "pandas", "ok": True, "detail": pd.__version__},
        {"name": "config.yaml", "ok": CONFIG_FILE.exists(), "detail": str(CONFIG_FILE)},
        {"name": "Pasta de musicas", "ok": Path(str(paths.get("music_dir") or "")).exists(), "detail": str(paths.get("music_dir") or "")},
        {"name": "Pasta de estado", "ok": Path(str(paths.get("state_dir") or "")).exists(), "detail": str(paths.get("state_dir") or "")},
        {"name": "Google Sheets URL", "ok": bool(source.get("google_sheet_csv")), "detail": str(source.get("google_sheet_csv") or "")},
    ]
    return {"ok": True, "checks": checks}


YOUTUBE_WINDOW = None


def youtube_window_status(ticket):
    window = YOUTUBE_WINDOW
    if not window or window[0] != ticket:
        return {"ok": False, "error": "Conexão interrompida. Abra o YouTube novamente."}
    exit_code = window[1].poll()
    if exit_code not in (None, 0):
        return {"ok": False, "error": "A janela do Chrome foi interrompida. Tente novamente."}
    return {"ok": True, "closed": exit_code == 0}


def open_youtube_session():
    global YOUTUBE_WINDOW
    if YOUTUBE_WINDOW and YOUTUBE_WINDOW[1].poll() is None:
        return {"ok": True, "ticket": YOUTUBE_WINDOW[0]}

    candidates = [
        Path(os.environ[key]) / "Google" / "Chrome" / "Application" / "chrome.exe"
        for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(key)
    ]
    if sys.platform == "darwin":
        candidates.extend(root / "Google Chrome.app/Contents/MacOS/Google Chrome"
                          for root in (Path("/Applications"), Path.home() / "Applications"))
    chrome = next((str(path) for path in candidates if path.is_file()), None) or shutil.which("google-chrome") or shutil.which("chrome")
    if not chrome:
        return {"ok": False, "missing": True, "error": "Não encontrei o Google Chrome neste computador."}
    profile = youtube_session_dir()
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    process = subprocess.Popen([chrome, f"--user-data-dir={profile}", "--profile-directory=Default",
                      "--no-first-run", "--no-default-browser-check", "--disable-background-mode", "--new-window",
                      "https://www.youtube.com/"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    YOUTUBE_WINDOW = (uuid.uuid4().hex, process)
    return {"ok": True, "ticket": YOUTUBE_WINDOW[0]}


def open_music_folder() -> Dict[str, Any]:
    config = read_yaml_file(CONFIG_FILE)
    music_dir = str((config.get("paths") or {}).get("music_dir") or "").strip()
    if not music_dir:
        return {"ok": False, "error": "Configure paths.music_dir antes de abrir a pasta."}

    folder = Path(music_dir).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)

    if sys.platform == "win32":
        os.startfile(str(folder))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])

    return {"ok": True, "path": str(folder)}


def choose_folder(initial_dir: str = "") -> Dict[str, Any]:
    """Open a native folder picker and return the selected path without saving it."""
    if sys.platform == "darwin":
        result = subprocess.run(
            ["osascript", "-e", 'POSIX path of (choose folder with prompt "Escolha a pasta para o IMD")'],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if result.returncode:
            if "User canceled" in result.stderr:
                return {"ok": True, "path": "", "cancelled": True}
            raise RuntimeError("Não foi possível abrir o seletor de pastas do macOS.")
        selected = result.stdout.strip()
        return {"ok": True, "path": str(Path(selected)), "cancelled": not bool(selected)}

    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError as exc:
        raise RuntimeError("O seletor de pastas não está disponível nesta instalação.") from exc

    initial = Path(str(initial_dir or "")).expanduser()
    if not initial.is_dir():
        initial = Path.home()
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        root.update()
        selected = filedialog.askdirectory(
            parent=root,
            initialdir=str(initial),
            title="Escolha a pasta para o IMD",
            mustexist=True,
        )
    finally:
        root.destroy()
    return {"ok": True, "path": str(Path(selected)) if selected else "", "cancelled": not bool(selected)}


def configured_music_dir() -> Path:
    config = read_yaml_file(CONFIG_FILE)
    music_dir = str((config.get("paths") or {}).get("music_dir") or "").strip()
    if not music_dir:
        raise RuntimeError("Configure paths.music_dir antes de analisar a biblioteca.")
    return Path(music_dir).expanduser().resolve()


V2_BATCH = "library_v2"


def latest_batch():
    with TASK_LOCK:
        task = latest_task(V2_BATCH)
        return {"ok": True, "task": task.snapshot() if task else None}


def start_library_batch():
    root = configured_music_dir().resolve()
    if not root.is_dir():
        raise ValueError("Pasta da biblioteca indisponível.")
    with TASK_LOCK:
        if active_task(V2_BATCH):
            return latest_batch()
        task = BackgroundTask(id=str(uuid.uuid4()), kind=V2_BATCH, command=[],
                              started_at=datetime.now().isoformat(timespec="microseconds"))
        persist_task(task)
        TASKS[task.id] = task
        try:
            threading.Thread(target=run_library_batch, args=(task, root), daemon=True).start()
        except RuntimeError:
            task.status = "failed"
            task.finished_at = now_iso()
            persist_task(task)
            raise
        return latest_batch()


def run_library_batch(task, root):
    try:
        import imd_v2
        from imd_library import database_path

        database = database_path()
        items = imd_v2.library(root, database)
        queue = [item for item in items if not item["analyzed"]]
        with TASK_LOCK:
            if task.status == "pending":
                task.status = "running"
            task.progress = dict(total=len(queue), skipped=len(items)-len(queue),
                                 processed=0, failed=0, current="")
            persist_task(task)
        for item in queue:
            with TASK_LOCK:
                if task.status == "canceling":
                    break
                task.progress["current"] = item["title"] or item["file"]
            try:
                path = imd_v2.local_file(root, item["file"])
                imd_v2.analyze(path, database)
            except Exception as exc:
                with TASK_LOCK:
                    task.progress["failed"] += 1
                    task.logs.append(f'{item["file"]} — {exc}')
            with TASK_LOCK:
                task.progress["processed"] += 1
                persist_task(task)
        with TASK_LOCK:
            task.status = "canceled" if task.status == "canceling" else "succeeded"
    except Exception as exc:
        with TASK_LOCK:
            task.status = "failed"
            task.logs.append(f"Falha na análise da biblioteca — {exc}")
    finally:
        with TASK_LOCK:
            task.progress["current"] = ""
            task.finished_at = now_iso()
            persist_task(task)


def start_music_analysis_task() -> Dict[str, Any]:
    try:
        library = configured_music_dir()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if not library.is_dir():
        return {"ok": False, "error": f"Pasta da biblioteca nao encontrada: {library}"}

    with TASK_LOCK:
        current = active_task("analysis")
        if current:
            return {"ok": False, "error": "Ja existe uma analise em andamento.", "task": current.snapshot()}
        ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
        command = analysis_worker_command(library, ANALYSIS_REPORT_FILE)
        task = start_background_task("analysis", command)
    return {"ok": True, "task": task.snapshot()}


def load_analysis_report() -> Dict[str, Any] | None:
    if not ANALYSIS_REPORT_FILE.is_file():
        return None
    try:
        from audio_analysis import ANALYSIS_METHOD_VERSION, classify_audio, summarize_results

        data = json.loads(ANALYSIS_REPORT_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        items = data.get("items")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("error"):
                    item.setdefault("strengths", [])
                elif item.get("method_version") != ANALYSIS_METHOD_VERSION:
                    item.update(classify_audio(item))
                item["method_version"] = ANALYSIS_METHOD_VERSION
            data["counts"] = summarize_results(item for item in items if isinstance(item, dict))
            data["method_version"] = ANALYSIS_METHOD_VERSION
        return data
    except Exception:
        return None


def latest_analysis_payload() -> Dict[str, Any]:
    task = latest_task("analysis")
    return {
        "ok": True,
        "task": task.snapshot() if task else None,
        "report": load_analysis_report(),
    }


def analyze_uploaded_audio(filename: str, content: bytes) -> Dict[str, Any]:
    from audio_analysis import AUDIO_EXTENSIONS, analyze_audio_file

    safe_name = Path(str(filename or "musica")).name
    extension = Path(safe_name).suffix.lower()
    if extension not in AUDIO_EXTENSIONS:
        supported = ", ".join(sorted(AUDIO_EXTENSIONS))
        raise ValueError(f"Formato nao suportado. Use: {supported}.")
    if not content:
        raise ValueError("O arquivo de audio esta vazio.")
    if len(content) > MAX_AUDIO_UPLOAD_FILE_BYTES:
        raise ValueError("O arquivo de audio excede o limite de 100 MB.")

    ANALYSIS_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    temporary = ANALYSIS_UPLOAD_DIR / f"{uuid.uuid4().hex}{extension}"
    temporary.write_bytes(content)
    try:
        result = analyze_audio_file(temporary, display_name=safe_name)
        return {"ok": True, "result": result}
    finally:
        temporary.unlink(missing_ok=True)


def spotify_check_payload(url: str) -> Dict[str, Any]:
    url = str(url or "").strip()
    if not url:
        return {"ok": False, "error": "Informe um link do Spotify."}
    try:
        import music_downloader

        collection = music_downloader.spotify_embed_fetch_collection(url, force_refresh=True, write_cache=False)
        if not collection or not collection.get("tracks"):
            return {
                "ok": False,
                "error": "Nao foi possivel extrair musicas desse link.",
                "url": music_downloader.normalize_spotify_url(url),
            }
        return {
            "ok": True,
            "url": collection.get("url"),
            "name": collection.get("name") or "",
            "entity_type": collection.get("entity_type") or "",
            "count": len(collection.get("tracks") or []),
            "partial_possible": bool(collection.get("partial_possible")),
            "sample": (collection.get("tracks") or [])[:5],
        }
    except Exception as e:
        return {"ok": False, "error": format_error(e), "url": url}


def start_conversion_task() -> Dict[str, Any]:
    with TASK_LOCK:
        if active_task("download") or active_task(V2_BATCH):
            return {"ok":False,"error":"Aguarde o download ou a análise em lote terminar antes da conversão."}
        current = active_task("conversion")
        if current:
            return {"ok": False, "error": "Ja existe uma conversao em andamento.", "task": current.snapshot()}
        command = worker_command("--conversion-only")
        task = start_background_task("conversion", command)
    return {"ok": True, "task": task.snapshot()}


def start_download_task(options: Dict[str, Any]) -> Dict[str, Any]:
    if options.get("audio_url"):
        return start_audio_download_task(options)
    command = worker_command()
    if options.get("reescan_list"):
        command.append("--reescan-list")
    else:
        command.append("--no-reescan-list")
    if options.get("dry_run"):
        command.append("--dry-run")
    else:
        command.append("--no-dry-run")

    row_selection = str(options.get("row_selection") or "").strip()
    if row_selection:
        try:
            parse_row_selection(row_selection)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        command += ["--row-selection", row_selection]
    else:
        only_row = options.get("only_row")
        if only_row not in (None, ""):
            command += ["--only-row", str(int(only_row))]

    only_url = str(options.get("only_url") or "").strip()
    if only_url:
        command += ["--only-url", only_url]

    if options.get("tagmusic") is not None:
        command.append("--tagmusic" if options.get("tagmusic") else "--no-tagmusic")

    with TASK_LOCK:
        current = active_task("download")
        if current:
            return {"ok": False, "error": "Ja existe um download em andamento.", "task": current.snapshot()}
        task = start_background_task("download", command)
    return {"ok": True, "task": task.snapshot()}


def start_quick_download(value: str) -> Dict[str, Any]:
    value = value.strip()
    if not value or len(value) > 2048 or "\n" in value or "\r" in value:
        return {"ok": False, "error": "Informe um link ou o nome de uma música por vez."}

    # Accept pasted addresses without a scheme while keeping names like AC/DC valid.
    looks_like_url = re.match(r"(?i)^(?:[\w+.-]+:/{2}|[\w.-]+\.[a-z]{2,}/|www\.)", value)
    if looks_like_url:
        try:
            parsed = urlparse(value if "://" in value else "https://" + value)
            if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password or parsed.port not in {None, 80, 443}:
                raise ValueError
        except ValueError:
            return {"ok": False, "error": "Cole um link válido do YouTube, SoundCloud ou Spotify."}

        if parsed.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be",
                               "soundcloud.com", "www.soundcloud.com", "m.soundcloud.com", "on.soundcloud.com"}:
            provider = "soundcloud" if parsed.hostname.endswith("soundcloud.com") else "youtube"
            source_format = str((read_yaml_file(CONFIG_FILE).get("audio") or {}).get("format") or "").strip().lower()
            return start_audio_download_task({
                "audio_provider": provider,
                "audio_url": parsed.geturl(),
                "audio_format": source_format if source_format in {"mp3", "wav", "flac", "m4a"} else "mp3",
            })

        if parsed.hostname == "open.spotify.com":
            match = re.fullmatch(r"/(?:intl-[a-z]{2}/)?(?:embed/)?(track|album|playlist|artist)/([A-Za-z0-9]{22})/?", parsed.path)
            if not match:
                return {"ok": False, "error": "Use um link de faixa, álbum, playlist ou artista do Spotify."}
            kind, entity_id = match.groups()
            return start_rows_download_task(
                [{"Spotify Playlist (link)": f"https://open.spotify.com/{kind}/{entity_id}"}],
                {"tagmusic": False},
            )
        return {"ok": False, "error": "Use um link do YouTube, SoundCloud ou Spotify."}

    parts = re.split(r"\s+[-–—]\s+", value, maxsplit=1)
    artist, title = parts if len(parts) == 2 else ("", value)
    if not title.strip():
        return {"ok": False, "error": "Informe o nome da música."}
    return start_rows_download_task([{"Artista": artist.strip(), "Musica": title.strip()}], {"tagmusic": False})


def resolve_soundcloud_link(url: str) -> str:
    for _ in range(5):
        parsed = urlparse(url)
        if (parsed.scheme not in {"http", "https"}
                or parsed.hostname not in {"on.soundcloud.com", "soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"}
                or parsed.username or parsed.password or parsed.port not in {None, 80, 443}):
            raise ValueError("O link curto não aponta para uma faixa do SoundCloud.")
        if parsed.hostname != "on.soundcloud.com":
            return url
        with requests.get(url, allow_redirects=False, stream=True, timeout=15) as response:
            response.raise_for_status()
            location = response.headers.get("Location")
            if response.status_code not in {301, 302, 303, 307, 308} or not location:
                raise ValueError("Não foi possível abrir o link curto. Copie o link da faixa no SoundCloud.")
            url = urljoin(url, location)
    raise ValueError("O link curto redirecionou muitas vezes. Use o link completo da faixa.")


def start_audio_download_task(options: Dict[str, Any], *, queue_title=None, prepare_only=False) -> Dict[str, Any] | list:
    url = str(options.get("audio_url") or "").strip()
    parsed = urlparse(url)
    provider = str(options.get("audio_provider") or "youtube")
    if provider == "soundcloud":
        if parsed.hostname == "on.soundcloud.com":
            try:
                url = resolve_soundcloud_link(url)
                parsed = urlparse(url)
            except (ValueError, requests.RequestException) as error:
                return {"ok": False, "error": f"Não foi possível resolver o link SoundCloud: {error}"}
        if (parsed.scheme not in {"http", "https"}
                or parsed.hostname not in {"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"}
                or parsed.username or parsed.password or parsed.port not in {None, 80, 443}):
            return {"ok": False, "error": "Cole o link completo da faixa no SoundCloud (soundcloud.com/artista/faixa)."}
        parts = parsed.path.strip("/").split("/")
        if (len(parts) != 2 or not all(re.fullmatch(r"[\w-]+", part) for part in parts)
                or parts[0] in {"discover", "search", "stations", "you"}
                or parts[1] in {"sets", "tracks", "albums", "reposts", "likes", "spotlight", "comments"}):
            return {"ok": False, "error": "Use o link de uma faixa individual, não de perfil ou playlist."}
        url = "https://soundcloud.com/" + "/".join(parts)
    elif provider == "youtube":
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"} or parsed.username or parsed.password:
            return {"ok": False, "error": "Informe um link de vídeo do YouTube."}
        video_id = parsed.path.strip("/") if parsed.hostname == "youtu.be" else (
            parse_qs(parsed.query).get("v", [""])[0] if parsed.path == "/watch" else
            parsed.path.split("/")[2] if re.fullmatch(r"/(shorts|live|embed)/[^/]+/?", parsed.path) else "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            return {"ok": False, "error": "Use um vídeo individual, não uma playlist ou canal."}
        url = f"https://www.youtube.com/watch?v={video_id}"
    else:
        return {"ok": False, "error": "Origem de áudio inválida."}
    audio_format = str(options.get("audio_format") or "wav")
    if audio_format not in {"wav", "mp3", "flac", "m4a"}:
        return {"ok": False, "error": "Formato de áudio inválido."}
    destination = str(options.get("audio_destination") or configured_music_dir()).strip()
    genre = str(options.get("audio_genre") or "").strip()
    if genre:
        genre_parts = [part.strip() for part in genre.split("/")]
        invalid_part = any(
            part in {"", ".", ".."}
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', part)
            or part.endswith((".", " "))
            or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part)
            for part in genre_parts
        )
        if invalid_part or len(genre) > 100:
            return {"ok": False, "error": "Use categorias separadas por /, por exemplo Samples/Vozes. Evite barras no começo, no fim e caracteres especiais."}
        destination = str(Path(destination).joinpath(*genre_parts))
    command = worker_command("--audio-url", url, "--audio-format", audio_format,
                             "--audio-destination", destination,
                             "--audio-name", str(options.get("audio_name") or "").strip())
    if prepare_only:
        return command
    if queue_title is not None:
        audio = dict(audio_url=url, audio_provider=provider, audio_format=audio_format,
                     audio_destination=destination, audio_name=command[-1])
        return enqueue_download(command, command[-1] or queue_title or url, audio_format, audio)
    with TASK_LOCK:
        current = active_task("download")
        if current:
            return {"ok": False, "error": "Já existe um download em andamento.", "task": current.snapshot()}
        task = start_background_task("download", command)
    return {"ok": True, "task": task.snapshot()}


def start_tag_music_task(force: bool = False) -> Dict[str, Any]:
    command = worker_command("--tagmusic", "--tag-force" if force else "--no-tag-force")
    with TASK_LOCK:
        current = active_task("download")
        if current:
            return {"ok": False, "error": "Ja existe um download ou tageamento em andamento.", "task": current.snapshot()}
        task = start_background_task("download", command)
    return {"ok": True, "task": task.snapshot()}


def normalize_rows_for_import(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [normalize_import_row(row, index) for index, row in enumerate(rows)]


def validate_rows(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    normalized = normalize_rows_for_import(rows)
    issues: List[Dict[str, Any]] = []
    seen: Dict[str, int] = {}
    for row in normalized:
        key = "|".join([row.get("artist", "").lower(), row.get("title", "").lower(), row.get("spotify_url", "").lower()])
        if key.strip("|"):
            if key in seen:
                issues.append({"row_number": row["row_number"], "severity": "warning", "message": f"Possivel duplicada da linha {seen[key]}."})
            else:
                seen[key] = row["row_number"]
        if row["type"] == "empty":
            issues.append({"row_number": row["row_number"], "severity": "error", "message": "Linha sem artista/musica e sem URL Spotify."})
        if row.get("spotify_url") and "open.spotify.com/" not in row["spotify_url"]:
            issues.append({"row_number": row["row_number"], "severity": "error", "message": "URL Spotify parece invalida."})
        if row["type"] == "manual" and not row.get("genre"):
            issues.append({"row_number": row["row_number"], "severity": "warning", "message": "Genero vazio."})
    return {"ok": True, "counts": {"rows": len(normalized), "issues": len(issues)}, "issues": issues, "rows": normalized[:500]}


def start_rows_download_task(rows: List[Dict[str, Any]], options: Dict[str, Any], *, queue_title=None) -> Dict[str, Any]:
    if not rows:
        return {"ok": False, "error": "Nenhuma linha selecionada."}
    with TASK_LOCK:
        if queue_title is None and (current := active_task("download")):
            return {"ok": False, "error": "Já existe um download em andamento.", "task": current.snapshot()}
        import_id = str(uuid.uuid4())
        normalized = normalize_rows_for_import(rows)
        csv_path = save_import_csv(import_id, normalized)
        IMPORTS[import_id] = {"filename": "selected_rows.csv", "csv_path": str(csv_path), "counts": {"total": len(normalized)}}
        return start_import_download_task(import_id, options, queue_title=queue_title)


def start_failure_retry_task(options: Dict[str, Any]) -> Dict[str, Any]:
    history = load_history_payload()
    rows = []
    for line in history["files"].get("failed_items", []):
        try:
            item = json.loads(line)
            rows.append(
                {
                    "Artista": item.get("artist", ""),
                    "Musica": item.get("title", ""),
                    "(opcional) Tag/Genero": item.get("genre", ""),
                    "Spotify Playlist (link)": item.get("spotify_url", ""),
                }
            )
        except Exception:
            continue
    rows = [row for row in rows if row.get("Spotify Playlist (link)") or row.get("Musica")]
    if not rows:
        rows = failure_lines_to_rows(history["files"].get("erros", []))
    if not rows:
        return {"ok": False, "error": "Nenhuma falha reaproveitavel encontrada em erros.txt."}
    return start_rows_download_task(rows, options)


def start_import_download_task(import_id: str, options: Dict[str, Any], *, queue_title=None, prepare_only=False) -> Dict[str, Any] | list:
    imported = IMPORTS.get(import_id)
    csv_path = Path(imported["csv_path"]) if imported else IMPORT_DIR / f"{import_id}.csv"
    if not csv_path.exists():
        return {"ok": False, "error": "Importacao nao encontrada. Faca o preview do arquivo novamente."}

    command = worker_command("--input-file", str(csv_path))
    if "list_format" in options:
        fmt = str(options["list_format"]).lower()
        if fmt not in {"mp3", "m4a", "wav", "flac"}:
            return {"ok": False, "error": "Formato de lista inválido."}
        destination = str(options.get("list_destination") or "").strip()
        if destination and not Path(destination).expanduser().is_absolute():
            return {"ok": False, "error": "Informe o caminho completo da pasta de destino."}
        command.extend(["--list-format", fmt, "--list-destination",
                        str(Path(destination).expanduser() if destination else configured_music_dir()),
                        "--no-conversion-only"])
    if options.get("reescan_list"):
        command.append("--reescan-list")
    else:
        command.append("--no-reescan-list")
    if options.get("dry_run"):
        command.append("--dry-run")
    else:
        command.append("--no-dry-run")
    if options.get("tagmusic") is not None:
        command.append("--tagmusic" if options.get("tagmusic") else "--no-tagmusic")

    if prepare_only:
        return command
    if queue_title is not None:
        saved = {k: options[k] for k in ("list_format", "reescan_list", "dry_run", "tagmusic") if k in options}
        if "list_format" in saved:
            saved["list_destination"] = command[command.index("--list-destination")+1]
        return enqueue_download(command, queue_title or "Lista", str(options.get("list_format") or ""),
                                list_spec={"id": import_id, "options": saved})
    with TASK_LOCK:
        current = active_task("download")
        if current:
            return {"ok": False, "error": "Ja existe um download em andamento.", "task": current.snapshot()}
        task = start_background_task("download", command)
    return {"ok": True, "task": task.snapshot()}


def task_payload(task_id: str) -> Dict[str, Any]:
    with TASK_LOCK:
        task = TASKS.get(task_id)
    if not task:
        return {"ok": False, "error": "Tarefa nao encontrada."}
    return {"ok": True, "task": task.snapshot()}


def cancel_task(task_id: str, *, queued_only=False) -> Dict[str, Any]:
    with TASK_LOCK:
        task = TASKS.get(task_id)
        if queued_only and task and task.status != "queued":
            return {"ok": False, "error": "A faixa já saiu da espera. Confira o download atual."}
        if task and task.kind == "download":
            if task.status == "queued":
                task.status = "canceled"
                task.finished_at = datetime.now().isoformat(timespec="microseconds")
                persist_task(task)
            elif task.status in ("pending", "running"):
                task.status = "canceling"
                task.logs.append("Cancelamento solicitado.")
                persist_task(task)
                if task.process and task.process.poll() is None:
                    terminate_process_tree(task.process)
            return {"ok": True, "task": task.snapshot()}
        if task and task.kind == V2_BATCH:
            if task.status in ("pending", "running"):
                task.status = "canceling"
            return {"ok": True, "task": task.snapshot()}
    if not task:
        return {"ok": False, "error": "Tarefa nao encontrada."}
    if task.status not in ("pending", "running"):
        return {"ok": True, "task": task.snapshot()}

    task.status = "canceling"
    task.logs.append("Cancelamento solicitado.")
    if task.process and task.process.poll() is None:
        terminate_process_tree(task.process)
    persist_task(task)
    return {"ok": True, "task": task.snapshot()}


def terminate_process_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            result = subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode != 0:
                process.terminate()
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except Exception:
        process.terminate()


def config_summary(config: Dict[str, Any]) -> Dict[str, Any]:
    conversion = config.get("conversion", {}) if isinstance(config.get("conversion"), dict) else {}
    execution = config.get("execution", {}) if isinstance(config.get("execution"), dict) else {}
    paths = config.get("paths", {}) if isinstance(config.get("paths"), dict) else {}
    audio = config.get("audio", {}) if isinstance(config.get("audio"), dict) else {}
    source = config.get("source", {}) if isinstance(config.get("source"), dict) else {}

    return {
        "music_dir": paths.get("music_dir"),
        "audio_format": audio.get("format"),
        "dry_run": execution.get("dry_run"),
        "reescan_list": execution.get("reescan_list"),
        "conversion_enabled": conversion.get("enable"),
        "conversion_only": conversion.get("conversion_only"),
        "conversion": f"{conversion.get('source_format')} -> {conversion.get('destination_format')}",
        "conversion_workers": conversion.get("workers"),
        "google_sheet_configured": bool(source.get("google_sheet_csv")),
    }


def load_dashboard_data() -> Dict[str, Any]:
    config = read_yaml_file(CONFIG_FILE)
    valid, messages = validate_config_files()
    return {
        "ok": True,
        "config": config,
        "summary": config_summary(config),
        "validation": {
            "ok": valid,
            "messages": messages,
        },
    }


def normalize_sheet_value(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass
    return str(value).strip()


def normalize_import_row(row: Dict[str, Any], index: int) -> Dict[str, Any]:
    aliases = {"artista":"Artista", "artist":"Artist", "música":"Música", "musica":"Musica",
               "título":"Title", "titulo":"Title", "title":"Title", "track":"Track",
               "gênero":"Gênero", "genero":"Genero", "genre":"Genre", "url":"URL",
               "spotify":"Spotify", "link":"URL", "spotify playlist (link)":"Spotify Playlist (link)"}
    clean = {aliases.get(str(key).strip().casefold(), str(key).strip()): normalize_sheet_value(value)
             for key, value in row.items()}
    spotify_url = clean.get("Spotify Playlist (link)", "") or clean.get("Spotify", "") or clean.get("URL", "") or clean.get("Url", "")
    artist = clean.get("Artista", "") or clean.get("Artist", "")
    title = clean.get("Musica", "") or clean.get("Música", "") or clean.get("Title", "") or clean.get("Track", "")
    genre = clean.get("(opcional) Tag/Genero", "") or clean.get("Genero", "") or clean.get("Gênero", "") or clean.get("Genre", "")
    row_type = classify_sheet_row(
        {
            "Spotify Playlist (link)": spotify_url,
            "Artista": artist,
            "Musica": title,
        }
    )
    return {
        "row_number": index + 1,
        "type": row_type,
        "artist": artist,
        "title": title,
        "genre": genre,
        "spotify_url": spotify_url,
        "raw": clean,
    }


def parse_txt_import(text: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for index, line in enumerate(text.splitlines()):
        value = line.strip()
        if not value:
            continue
        if "open.spotify.com/" in value:
            row = {"Spotify Playlist (link)": value}
        elif re.search(r"\s+[-–—]\s+", value):
            artist, title = re.split(r"\s+[-–—]\s+", value, maxsplit=1)
            row = {"Artista": artist.strip(), "Musica": title.strip()}
        else:
            row = {"Musica": value}
        rows.append(normalize_import_row(row, len(rows)))
    return rows


def parse_import_file(filename: str, content: bytes, *, preview_only=False) -> Dict[str, Any]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".txt":
        rows = parse_txt_import(content.decode("utf-8-sig"))
        columns = ["Artista", "Musica", "Spotify Playlist (link)"]
    elif suffix == ".csv":
        text = content.decode("utf-8-sig")
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t").delimiter
        except csv.Error:
            delimiter = ","
        reader = csv.DictReader(StringIO(text), delimiter=delimiter)
        columns = reader.fieldnames or []
        rows = [normalize_import_row(row, index) for index, row in enumerate(reader)]
    elif suffix == ".xlsx":
        df = pd.read_excel(BytesIO(content))
        df = df.fillna("")
        columns = [str(col) for col in df.columns]
        rows = [normalize_import_row(row.to_dict(), index) for index, row in df.iterrows()]
    else:
        raise ValueError("Formato nao suportado. Use txt, csv ou xlsx.")

    if preview_only:
        return {"ok": True, "rows": [{k: r[k] for k in ("artist", "title", "genre", "spotify_url")} for r in rows]}
    import_id = str(uuid.uuid4())
    csv_path = save_import_csv(import_id, rows)
    counts = {"total": len(rows), "playlist": 0, "artist": 0, "manual": 0, "empty": 0}
    for row in rows:
        counts[row["type"]] = counts.get(row["type"], 0) + 1
    IMPORTS[import_id] = {"filename": filename, "csv_path": str(csv_path), "counts": counts}
    return {
        "ok": True,
        "import_id": import_id,
        "filename": filename,
        "csv_path": str(csv_path),
        "columns": columns,
        "counts": counts,
        "rows": rows[:500],
        "truncated": len(rows) > 500,
    }


def save_import_csv(import_id: str, rows: List[Dict[str, Any]]) -> Path:
    IMPORT_DIR.mkdir(exist_ok=True)
    csv_path = IMPORT_DIR / f"{import_id}.csv"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["Artista", "Musica", "(opcional) Tag/Genero", "Spotify Playlist (link)"])
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "Artista": row.get("artist", ""),
                    "Musica": row.get("title", ""),
                    "(opcional) Tag/Genero": row.get("genre", ""),
                    "Spotify Playlist (link)": row.get("spotify_url", ""),
                }
            )
    return csv_path


def classify_sheet_row(row: Dict[str, str]) -> str:
    spotify_url = row.get("Spotify Playlist (link)", "") or row.get("Spotify", "") or row.get("URL", "")
    artist = row.get("Artista", "")
    title = row.get("Musica", "")
    if "open.spotify.com/playlist/" in spotify_url:
        return "playlist"
    if "open.spotify.com/artist/" in spotify_url:
        return "artist"
    if re.match(r"^https://open\.spotify\.com/(?:track|album)/", spotify_url):
        return "spotify"
    if artist or title:
        return "manual"
    return "empty"


def read_sheet_dataframe(url_or_path: str, disable_ssl_verify: bool = False) -> pd.DataFrame:
    normalized_source = normalize_google_sheet_csv_url(url_or_path)
    parsed = urlparse(normalized_source)
    if parsed.scheme in ("http", "https"):
        try:
            response = requests.get(
                normalized_source,
                timeout=30,
                verify=not disable_ssl_verify,
                headers={"User-Agent": "IMDLocal/0.1"},
            )
            response.raise_for_status()
            content = response.content.decode(response.encoding or "utf-8-sig")
        except requests.RequestException:
            context = ssl._create_unverified_context() if disable_ssl_verify else None
            with urllib.request.urlopen(normalized_source, timeout=30, context=context) as response:
                content = response.read().decode("utf-8-sig")
        return pd.read_csv(StringIO(content))
    return pd.read_csv(normalized_source)


def format_error(e: Exception) -> str:
    if isinstance(e, requests.RequestException):
        return str(e) or repr(e)
    if isinstance(e, urllib.error.URLError) and e.reason:
        return str(e.reason) or repr(e.reason)
    return str(e) or repr(e)


def load_sheet_preview(limit: int = 300) -> Dict[str, Any]:
    config = read_yaml_file(CONFIG_FILE)
    source = config.get("source", {}) if isinstance(config.get("source"), dict) else {}
    network = config.get("network", {}) if isinstance(config.get("network"), dict) else {}
    url = source.get("google_sheet_csv")
    if not url:
        return {"ok": False, "error": "source.google_sheet_csv nao esta configurado."}

    df = read_sheet_dataframe(str(url), bool(network.get("disable_ssl_verify")))
    df = df.fillna("")
    rows: List[Dict[str, Any]] = []
    counts = {"total": int(len(df)), "playlist": 0, "artist": 0, "manual": 0, "empty": 0}

    for index, raw_row in df.head(limit).iterrows():
        row = {str(key): normalize_sheet_value(value) for key, value in raw_row.to_dict().items()}
        row_type = classify_sheet_row(row)
        counts[row_type] = counts.get(row_type, 0) + 1
        rows.append(
            {
                "row_number": int(index) + 1,
                "type": row_type,
                "artist": row.get("Artista", ""),
                "title": row.get("Musica", ""),
                "genre": row.get("(opcional) Tag/Genero", ""),
                "spotify_url": row.get("Spotify Playlist (link)", "") or row.get("Spotify", "") or row.get("URL", ""),
                "raw": row,
            }
        )

    return {
        "ok": True,
        "limit": limit,
        "truncated": len(df) > limit,
        "columns": [str(col) for col in df.columns],
        "counts": counts,
        "rows": rows,
    }


class AppHandler(BaseHTTPRequestHandler):
    server_version = "IMDLocal/0.1"

    def reject_untrusted_local_request(self):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            return False
        host = str(self.headers.get("Host") or "").strip().lower()
        allowed = {"localhost", "127.0.0.1", "[::1]"}
        host_name = host.rsplit(":",1)[0] if host.count(":")==1 else host
        if host_name not in allowed:
            self.send_json({"ok":False,"error":"Acesso local não autorizado."},status=403)
            return True
        origin = str(self.headers.get("Origin") or "").strip()
        if origin:
            parsed_origin = urlparse(origin)
            try:
                port_ok = parsed_origin.port in (None, self.server.server_port)
            except ValueError:
                port_ok = False
            if parsed_origin.scheme != "http" or parsed_origin.hostname not in {"localhost","127.0.0.1","::1"} or not port_ok:
                self.send_json({"ok":False,"error":"Origem não autorizada."},status=403)
                return True
        fetch_site = str(self.headers.get("Sec-Fetch-Site") or "").lower()
        if fetch_site in {"cross-site","none"}:
            self.send_json({"ok":False,"error":"Origem não autorizada."},status=403)
            return True
        return False

    def do_GET(self) -> None:
        if self.reject_untrusted_local_request():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/v2/downloads":
            return self.send_json(download_queue())
        if parsed.path == "/api/v2/batch":
            return self.send_json(latest_batch())
        if parsed.path in {"/v2", "/v2/"}:
            return self.serve_static("/v2/index.html")
        if parsed.path in {"/api/v2/library", "/api/v2/audio", "/api/v2/cover"}:
            import imd_v2
            try:
                root = configured_music_dir()
                if parsed.path.endswith("/library"):
                    from imd_library import database_path, playlist_names
                    items = imd_v2.library(root, database_path())
                    return self.send_json({"ok": True, "items": items, "playlists": playlist_names(root, database_path())})
                name = parse_qs(parsed.query).get("file", [""])[0]
                path = imd_v2.local_file(root, name)
                if parsed.path.endswith("/cover"):
                    from imd_library import serve_cover
                    return serve_cover(self, path)
                return imd_v2.serve_audio(self, path)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except (ValueError, OSError, RuntimeError):
                return self.send_json({"ok": False, "error": "Confira a pasta e o arquivo na biblioteca."}, status=404)
        if parsed.path == "/api/health":
            self.send_json({"ok": True, "app": "imd-insane-music-downloader"})
            return
        if parsed.path == "/api/config":
            try:
                self.send_json(load_dashboard_data())
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, status=500)
            return
        if parsed.path.startswith("/api/tasks/"):
            task_id = parsed.path.rsplit("/", 1)[-1]
            payload = task_payload(task_id)
            self.send_json(payload, status=200 if payload.get("ok") else 404)
            return
        if parsed.path == "/api/conversion/latest":
            task = latest_task("conversion")
            self.send_json({"ok": True, "task": task.snapshot() if task else None})
            return
        if parsed.path == "/api/download/latest":
            task = latest_task("download")
            self.send_json({"ok": True, "task": task.snapshot() if task else None})
            return
        if parsed.path == "/api/analysis/latest":
            self.send_json(latest_analysis_payload())
            return
        if parsed.path == "/api/tasks":
            self.send_json(all_tasks_payload())
            return
        if parsed.path == "/api/history":
            self.send_json(load_history_payload())
            return
        if parsed.path == "/api/environment":
            self.send_json(environment_payload())
            return
        if parsed.path == "/api/sheet/preview":
            try:
                self.send_json(load_sheet_preview())
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        self.serve_static(parsed.path)

    def do_POST(self) -> None:
        if self.reject_untrusted_local_request():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/v2/queue":
            try:
                return self.send_json(change_queue(self.read_json_body()))
            except (ValueError, OSError) as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=400)
        if parsed.path == "/api/v2/downloads":
            try:
                payload = self.read_json_body()
                options = payload.get("options") or {}
                title = str(payload.get("title") or "")
                if not isinstance(options, dict):
                    raise ValueError("Opções inválidas.")
                if "rows" in payload:
                    result = start_rows_download_task(payload["rows"], options, queue_title=title)
                else:
                    result = start_audio_download_task(options, queue_title=title)
                return self.send_json(result, status=200 if result.get("ok") else 400)
            except Exception as exc:
                return self.send_json({"ok": False, "error": format_error(exc)}, status=400)
        if parsed.path == "/api/v2/batch":
            try:
                self.read_json_body()
                return self.send_json(start_library_batch())
            except (OSError, ValueError, RuntimeError) as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=400)
        if parsed.path == "/api/v2/list":
            try:
                if self.headers.get("Content-Type", "").startswith("multipart/form-data"):
                    name, content = self.read_multipart_file("file", MAX_UPLOAD_BODY_BYTES)
                else:
                    import imd_v2
                    name = "planilha.csv"
                    content = imd_v2.google_csv(self.read_json_body().get("url"), MAX_UPLOAD_BODY_BYTES)
                return self.send_json(parse_import_file(name, content, preview_only=True))
            except requests.RequestException:
                return self.send_json({"ok": False, "error": "Não consegui abrir a planilha. Confira o acesso pelo link ou envie o arquivo."}, status=400)
            except UnicodeDecodeError:
                return self.send_json({"ok": False, "error": "Salve o arquivo como UTF-8 e tente novamente."}, status=400)
            except ValueError as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=400)
            except Exception:
                return self.send_json({"ok": False, "error": "Não foi possível ler a lista. Confira o formato do arquivo."}, status=400)
        if parsed.path == "/api/v2/clip/export":
            import imd_v2
            try:
                payload = self.read_json_body()
                result = imd_v2.export_clip(configured_music_dir(), payload.get("file"),
                                            payload.get("start"), payload.get("end"))
                return self.send_json({"ok":True,**result})
            except (ValueError,RuntimeError,OSError) as exc:
                return self.send_json({"ok":False,"error":str(exc)},status=400)
        if parsed.path == "/api/v2/collection":
            import imd_library
            import imd_v2
            try:
                payload = self.read_json_body()
                root = configured_music_dir()
                action = payload.get("action")
                database = imd_library.database_path()
                if action in {"rename", "delete"}:
                    replacement = payload.get("replacement", "") if action == "rename" else None
                    if action == "rename" and not isinstance(replacement, str):
                        raise ValueError("Informe um nome válido.")
                    imd_library.manage_playlist(root, database, payload.get("name"), replacement)
                    return self.send_json({"ok": True})
                if action == "duplicates":
                    return self.send_json({"ok": True, "groups": imd_library.duplicates(root)})
                files = payload.get("files")
                if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
                    raise ValueError("Selecione as faixas.")
                paths = [imd_v2.local_file(root, f) for f in files]
                if action == "reveal":
                    if sys.platform == "win32":
                        subprocess.Popen(["explorer.exe", "/select,", str(paths[0])])
                    elif sys.platform == "darwin":
                        subprocess.Popen(["open", "-R", str(paths[0])])
                    else:
                        subprocess.Popen(["xdg-open", str(paths[0].parent)])
                elif action == "organize":
                    if any(root / f != path or (root / f).is_symlink() for f,path in zip(files,paths)):
                        raise ValueError("Não é possível mover atalhos.")
                    if active_task(V2_BATCH) or active_task("download"):
                        raise ValueError("Aguarde o fim da análise ou download antes de mover arquivos.")
                    result = imd_library.organize(root, paths, database, payload.get("confirmed"))
                    return self.send_json({"ok": True, **result})
                else:
                    imd_library.update_selection(root, paths, database, action, payload.get("name"), payload.get("fields"))
                return self.send_json({"ok": True})
            except Exception as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=400)
        if parsed.path in {"/api/v2/search", "/api/v2/analyze", "/api/v2/metadata"}:
            import imd_v2
            try:
                payload = self.read_json_body()
                if parsed.path.endswith("/search"):
                    return self.send_json(imd_v2.search(payload.get("query")))
                path = imd_v2.local_file(configured_music_dir(), str(payload.get("file", "")))
                from imd_library import database_path, save_edits
                if parsed.path.endswith("/metadata"):
                    save_edits(path, payload.get("fields"), database_path())
                    return self.send_json({"ok": True})
                return self.send_json({"ok": True, "analysis": imd_v2.analyze(path, database_path())})
            except ValueError as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=400)
            except Exception:
                message = "Não foi possível concluir a busca. Confira a conexão e tente novamente." if parsed.path.endswith("/search") else "Não foi possível analisar este arquivo."
                return self.send_json({"ok": False, "error": message}, status=502)
        if parsed.path == "/api/config":
            try:
                payload = self.read_json_body()
                result = save_config(payload.get("config"))
                status = 200 if result.get("ok") else 400
                self.send_json(result, status=status)
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, status=500)
            return
        if parsed.path == "/api/folder/choose":
            try:
                payload = self.read_json_body()
                result = choose_folder(str(payload.get("initial") or ""))
                self.send_json(result)
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, status=500)
            return
        if parsed.path == "/api/conversion/start":
            try:
                result = start_conversion_task()
                self.send_json(result, status=200 if result.get("ok") else 409)
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, status=500)
            return
        if parsed.path == "/api/download/start":
            try:
                payload = self.read_json_body()
                result = start_download_task(payload.get("options") or {})
                self.send_json(result, status=200 if result.get("ok") else 409)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path == "/api/download/quick":
            try:
                payload = self.read_json_body()
                value = payload.get("input")
                if not isinstance(value, str):
                    raise ValueError("Informe um link ou o nome de uma música.")
                result = start_quick_download(value)
                status = 200 if result.get("ok") else 409 if result.get("task") else 400
                self.send_json(result, status=status)
            except ValueError as e:
                self.send_json({"ok": False, "error": str(e)}, status=400)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path == "/api/spotify/check":
            try:
                payload = self.read_json_body()
                result = spotify_check_payload(str(payload.get("url") or ""))
                self.send_json(result, status=200 if result.get("ok") else 400)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path == "/api/tag-music/start":
            try:
                payload = self.read_json_body()
                result = start_tag_music_task(bool(payload.get("force")))
                self.send_json(result, status=200 if result.get("ok") else 409)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path in ("/api/youtube/connect-chrome", "/api/youtube/window", "/api/youtube/disconnect"):
            if self.headers.get("X-IMD-Action") != "connect-youtube":
                self.send_json({"ok": False, "error": "Abra a conexão pelo painel."}, status=403)
                return
            try:
                with TASK_LOCK:
                    if parsed.path.endswith("/window"):
                        result = youtube_window_status(self.headers.get("X-IMD-Window"))
                    elif parsed.path.endswith("/disconnect"):
                        if YOUTUBE_WINDOW and YOUTUBE_WINDOW[1].poll() is None:
                            return self.send_json({"ok":False,"error":"Feche primeiro a janela do YouTube aberta pelo IMD."},status=409)
                        profile=youtube_session_dir()
                        if profile.exists():
                            shutil.rmtree(profile)
                        result={"ok":True}
                    else:
                        result = open_youtube_session()
                self.send_json(result)
            except OSError:
                self.send_json({"ok": False, "error": "Não foi possível abrir a janela do Chrome."}, status=400)
            return
        if parsed.path == "/api/music-folder/open":
            try:
                result = open_music_folder()
                self.send_json(result, status=200 if result.get("ok") else 400)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path == "/api/analysis/start-library":
            try:
                result = start_music_analysis_task()
                self.send_json(result, status=200 if result.get("ok") else 409)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path == "/api/analysis/upload":
            try:
                filename, content = self.read_multipart_file("file", MAX_AUDIO_UPLOAD_BODY_BYTES)
                self.send_json(analyze_uploaded_audio(filename, content))
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=400)
            return
        if parsed.path == "/api/import/start":
            try:
                payload = self.read_json_body()
                result = start_import_download_task(str(payload.get("import_id") or ""), payload.get("options") or {})
                self.send_json(result, status=200 if result.get("ok") else 409)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path == "/api/rows/start":
            try:
                payload = self.read_json_body()
                result = start_rows_download_task(payload.get("rows") or [], payload.get("options") or {})
                self.send_json(result, status=200 if result.get("ok") else 400)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path == "/api/rows/validate":
            try:
                payload = self.read_json_body()
                self.send_json(validate_rows(payload.get("rows") or []))
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path == "/api/history/retry-failures":
            try:
                payload = self.read_json_body()
                result = start_failure_retry_task(payload.get("options") or {})
                self.send_json(result, status=200 if result.get("ok") else 400)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=500)
            return
        if parsed.path.startswith("/api/tasks/") and parsed.path.endswith("/cancel"):
            task_id = parsed.path.split("/")[-2]
            try:
                payload = self.read_json_body() if self.headers.get("Content-Length", "0") != "0" else {}
            except ValueError as exc:
                return self.send_json({"ok": False, "error": str(exc)}, status=400)
            result = cancel_task(task_id, queued_only=payload.get("queued_only") is True)
            self.send_json(result, status=200 if result.get("ok") else 404)
            return
        if parsed.path == "/api/import/preview":
            try:
                result = self.read_upload_preview()
                self.send_json(result)
            except Exception as e:
                self.send_json({"ok": False, "error": format_error(e)}, status=400)
            return
        self.send_error(404, "Endpoint nao encontrado")

    def read_json_body(self) -> Dict[str, Any]:
        raw = self.read_limited_body(MAX_JSON_BODY_BYTES).decode("utf-8")
        data = json.loads(raw or "{}")
        if not isinstance(data, dict):
            raise ValueError("Corpo da requisicao precisa ser JSON objeto.")
        return data

    def read_upload_preview(self) -> Dict[str, Any]:
        filename, content = self.read_multipart_file("file", MAX_UPLOAD_BODY_BYTES)
        return parse_import_file(filename, content)

    def read_multipart_file(self, field_name: str, limit: int) -> Tuple[str, bytes]:
        content_type = str(self.headers.get("Content-Type") or "")
        if "multipart/form-data" not in content_type.lower():
            raise ValueError("Envie o arquivo como multipart/form-data.")

        body = self.read_limited_body(limit)
        message = BytesParser(policy=email_policy).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii") + body
        )
        file_part = next(
            (
                part
                for part in message.iter_parts()
                if part.get_param("name", header="content-disposition") == field_name and part.get_filename()
            ),
            None,
        )
        if file_part is None:
            raise ValueError(f"Envie um arquivo no campo {field_name}.")
        content = file_part.get_payload(decode=True) or b""
        return str(file_part.get_filename()), content

    def read_limited_body(self, limit: int) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length < 0:
            raise ValueError("Content-Length invalido.")
        if length > limit:
            raise ValueError(f"Corpo da requisicao excede o limite de {limit // (1024 * 1024)} MB.")
        return self.rfile.read(length)

    def serve_static(self, request_path: str) -> None:
        rel_path = request_path.lstrip("/") or "index.html"
        target = (WEB_DIR / rel_path).resolve()
        try:
            target.relative_to(WEB_DIR.resolve())
        except ValueError:
            self.send_error(404, "Arquivo nao encontrado")
            return
        if not target.is_file():
            self.send_error(404, "Arquivo nao encontrado")
            return

        content_type, _ = mimetypes.guess_type(str(target))
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        if rel_path == "v2/index.html":
            self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' https://i.ytimg.com; frame-src https://www.youtube-nocookie.com; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        else:
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def run_server(host: str = "127.0.0.1", port: int = 8765) -> None:
    load_persisted_tasks()
    server = ThreadingHTTPServer((host, port), AppHandler)
    print(f"Painel local rodando em http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.", flush=True)
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Painel local do IMD Insane Music Downloader")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    run_server(args.host, args.port)


if __name__ == "__main__":
    main()
