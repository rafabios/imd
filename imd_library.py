"""Incremental metadata index for the local IMD v2 library."""
import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import mutagen

from audio_analysis import AUDIO_EXTENSIONS, ANALYSIS_METHOD_VERSION
from imd_paths import default_state_dir

_scan_lock = threading.RLock()
VERSION = f"{ANALYSIS_METHOD_VERSION}.music1"
FIELDS = ("title", "artist", "album", "genre", "author", "kind")


def database_path():
    return default_state_dir() / "library-v2.sqlite3"


def connect(database):
    if database:
        database.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(database or ":memory:", timeout=15)
    db.execute("""CREATE TABLE IF NOT EXISTS edits (
        path TEXT PRIMARY KEY, fields TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS analysis (
        path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, version TEXT,
        bpm INTEGER, musical_key TEXT, report TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS playlists (root TEXT, name TEXT, PRIMARY KEY(root,name))")
    db.execute("CREATE TABLE IF NOT EXISTS membership (path TEXT, name TEXT, PRIMARY KEY(path,name))")
    return db


def save_edits(path, fields, database):
    if not isinstance(fields, dict) or any(k not in FIELDS or not isinstance(v, str)
                                         or len(v) > 240 for k, v in fields.items()):
        raise ValueError("Confira os campos da faixa.")
    if "title" in fields and not fields["title"].strip():
        raise ValueError("Informe o título da faixa.")
    with closing(connect(database)) as db, db:
        if fields:
            db.execute("INSERT OR REPLACE INTO edits VALUES (?,?)",
                       (str(path), json.dumps({k:v.strip() for k,v in fields.items()})))
        else:
            db.execute("DELETE FROM edits WHERE path=?", (str(path),))


def saved_analysis(path, database, compute):
    stat = path.stat()
    signature = (str(path), stat.st_size, stat.st_mtime_ns, VERSION)
    with closing(connect(database)) as db, db:
        row = db.execute("SELECT report FROM analysis WHERE path=? AND size=? AND mtime=? AND version=?",
                         signature).fetchone()
        if row:
            return dict(json.loads(row[0]), cached=True)
        report = compute(path)
        current = path.stat()
        if (current.st_size, current.st_mtime_ns) != signature[1:3]:
            raise ValueError("A faixa mudou durante a análise. Abra novamente.")
        db.execute("INSERT OR REPLACE INTO analysis VALUES (?,?,?,?,?,?,?)",
                   (*signature, report.get("bpm"), report.get("key"), json.dumps(report, allow_nan=False)))
        return dict(report, cached=False)


def artwork(media):
    tags = media.tags or {}
    if hasattr(tags, "getall"):
        frames = tags.getall("APIC")
        data = frames[0].data if frames else None
    elif getattr(media, "pictures", None):
        data = media.pictures[0].data
    elif tags.get("covr"):
        data = bytes(tags["covr"][0])
    else:
        return None
    if not data or len(data) > 8 * 1024 * 1024:
        return None
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", data
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", data
    return None


def read_metadata(path):
    result = dict(title=re.sub(r" \[[\w-]+\]$", "", path.stem), artist="", album="",
                  duration=None, cover=False)
    try:
        media = mutagen.File(path)
        if media is None:
            return result
        seconds = float(media.info.length)
        if math.isfinite(seconds) and seconds > 0:
            result["duration"] = max(1, round(seconds))
        tags = media.tags or {}
        for key, names in {"title": ("TIT2", "©nam", "title"),
                           "artist": ("TPE1", "©ART", "artist"),
                           "album": ("TALB", "©alb", "album"),
                           "genre": ("TCON", "©gen", "genre"),
                           "author": ("TCOM", "©wrt", "composer", "author"),
                           "kind": ("TMED", "TXXX:TYPE", "type", "media")}.items():
            for name in names:
                value = tags.get(name)
                if value:
                    text = str(value[0] if isinstance(value, list) else value).strip()
                    if text:
                        result[key] = text
                        break
        result["cover"] = artwork(media) is not None
    except (mutagen.MutagenError, OSError, ValueError, TypeError, AttributeError, IndexError):
        # A damaged tag must not hide the rest of the collection.
        pass
    return result


def audio_files(root):
    for folder, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if not name.startswith(".")
                   and not getattr(os.path, "isjunction", lambda p: False)(os.path.join(folder, name))]
        for name in files:
            path = Path(folder) / name
            if name.startswith(".") or path.suffix.lower() not in AUDIO_EXTENSIONS:
                continue
            try:
                if path.is_file() and path.resolve().is_relative_to(root):
                    yield path, path.stat()
            except (OSError, RuntimeError):
                continue


def scan(root, database=None):
    root = root.resolve()
    if not root.is_dir():
        return []
    with _scan_lock:
        if database:
            database.parent.mkdir(parents=True, exist_ok=True)
        with closing(connect(database)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS tracks (
                root TEXT, file TEXT, size INTEGER, mtime INTEGER, added INTEGER,
                metadata TEXT, PRIMARY KEY(root, file))""")
            if db.execute("PRAGMA user_version").fetchone()[0] < 3:
                db.execute("UPDATE tracks SET mtime=-1")
                db.execute("PRAGMA user_version=3")
            key = str(root)
            known = {row[0]: row[1:] for row in db.execute(
                "SELECT file,size,mtime,added,metadata FROM tracks WHERE root=?", (key,))}
            first_scan = not known
            now = time.time_ns()
            items = []
            for path, stat in audio_files(root):
                name = path.relative_to(root).as_posix()
                old = known.pop(name, None)
                signature = stat.st_size, stat.st_mtime_ns
                if old and old[:2] == signature:
                    added, metadata = old[2], json.loads(old[3])
                else:
                    added = old[2] if old else (stat.st_mtime_ns if first_scan else now)
                    metadata = read_metadata(path)
                    db.execute("INSERT OR REPLACE INTO tracks VALUES (?,?,?,?,?,?)",
                               (key, name, *signature, added, json.dumps(metadata)))
                identity = str(path.resolve())
                edit = db.execute("SELECT fields FROM edits WHERE path=?", (identity,)).fetchone()
                analysis = db.execute("SELECT bpm,musical_key,json_extract(report,'$.rating') FROM analysis WHERE path=? AND size=? AND mtime=? AND version=?",
                                      (identity, *signature, VERSION)).fetchone()
                original = {k:metadata.get(k, "") for k in FIELDS}
                if edit:
                    metadata.update(json.loads(edit[0]))
                lists = [row[0] for row in db.execute("SELECT name FROM membership WHERE path=?", (identity,))]
                items.append(dict(**metadata, file=name, format=path.suffix[1:].upper(),
                                  favorite="" in lists, playlists=[n for n in lists if n],
                                  rating=analysis[2] if analysis else None,
                                  original=original, edited=bool(edit), analyzed=bool(analysis),
                                  bpm=analysis[0] if analysis else None, key=analysis[1] if analysis else None,
                                  category=path.parent.name if path.parent != root else "",
                                  added=added // 1000000, modified=stat.st_mtime))
            db.executemany("DELETE FROM tracks WHERE root=? AND file=?", ((key, f) for f in known))
    return sorted(items, key=lambda t: (t["added"], t["modified"]), reverse=True)


def serve_cover(handler, path):
    try:
        media = mutagen.File(path)
        picture = artwork(media) if media is not None else None
    except (mutagen.MutagenError, OSError, ValueError, TypeError, AttributeError, IndexError):
        picture = None
    if not picture:
        return handler.send_error(404)
    mime, data = picture
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
    handler.send_header("Cache-Control", "private, max-age=3600")
    handler.end_headers()
    handler.wfile.write(data)


def playlist_names(root, database):
    with closing(connect(database)) as db:
        return [r[0] for r in db.execute("SELECT name FROM playlists WHERE root=? ORDER BY name COLLATE NOCASE",
                                         (str(root),))]


def manage_playlist(root, database, name, replacement=None):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Escolha uma playlist.")
    if replacement is not None:
        if not isinstance(replacement, str) or not 0 < len(replacement.strip()) <= 80:
            raise ValueError("Informe um nome válido.")
        replacement = replacement.strip()
    with _scan_lock, closing(connect(database)) as db, db:
        if not db.execute("DELETE FROM playlists WHERE root=? AND name=?", (str(root), name)).rowcount:
            raise ValueError("Playlist não encontrada.")
        if replacement is not None:
            try:
                db.execute("INSERT INTO playlists VALUES (?,?)", (str(root), replacement))
            except sqlite3.IntegrityError as exc:
                raise ValueError("Já existe uma playlist com esse nome.") from exc
        paths = [r[0] for r in db.execute("SELECT path FROM membership WHERE name=?", (name,))
                 if Path(r[0]).is_relative_to(root)]
        for path in paths:
            if replacement is None:
                db.execute("DELETE FROM membership WHERE path=? AND name=?", (path,name))
            else:
                db.execute("UPDATE membership SET name=? WHERE path=? AND name=?", (replacement,path,name))


def update_selection(root, paths, database, action, name="", fields=None):
    if not paths:
        raise ValueError("Selecione pelo menos uma faixa.")
    if action in {"add", "remove"}:
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 80:
            raise ValueError("Informe o nome da playlist.")
        name = name.strip()
    elif action in {"favorite", "unfavorite"}:
        name = ""
    elif action == "edit":
        if not isinstance(fields, dict) or not fields or any(
                k not in FIELDS[1:] or not isinstance(v, str) or not 0 < len(v.strip()) <= 240
                for k, v in fields.items()):
            raise ValueError("Preencha ao menos um campo válido.")
    else:
        raise ValueError("Ação inválida.")
    with _scan_lock, closing(connect(database)) as db, db:
        if action == "add":
            db.execute("INSERT OR IGNORE INTO playlists VALUES (?,?)", (str(root), name))
        for path in paths:
            if action == "edit":
                row = db.execute("SELECT fields FROM edits WHERE path=?", (str(path),)).fetchone()
                data = json.loads(row[0]) if row else {}
                data.update({k:v.strip() for k,v in fields.items()})
                db.execute("INSERT OR REPLACE INTO edits VALUES (?,?)", (str(path), json.dumps(data)))
            elif action in {"favorite", "add"}:
                db.execute("INSERT OR IGNORE INTO membership VALUES (?,?)", (str(path), name))
            else:
                db.execute("DELETE FROM membership WHERE path=? AND name=?", (str(path), name))


def duplicates(root):
    sizes, groups = {}, {}
    for path, stat in audio_files(root):
        if stat.st_size:
            sizes.setdefault(stat.st_size, []).append(path)
    for candidates in sizes.values():
        if len(candidates) < 2:
            continue
        for path in candidates:
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            groups.setdefault(digest.digest(), []).append(path.relative_to(root).as_posix())
    return [files for files in groups.values() if len(files) > 1]


def genre_plan(root, paths, database):
    selected = set(paths)
    plan, taken = [], set()
    for item in scan(root, database):
        src = root / item["file"]
        if src not in selected:
            continue
        genre = (item.get("genre") or "").strip()
        reason = ""
        if not genre:
            reason = "Sem estilo"
        elif (genre.startswith(".") or genre.endswith(".") or len(genre) > 100
              or re.search(r'[<>:"/\\|?*\x00-\x1f]', genre)
              or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", genre)):
            reason = "Estilo inválido para uma pasta"
        else:
            dst = root / genre / src.name
            if src == dst:
                reason = "Já organizada"
            elif src.is_symlink() or dst.parent.resolve() != dst.parent or dst.parent.is_symlink():
                reason = "Pasta ou arquivo vinculado"
            elif dst in taken or os.path.lexists(dst) or (dst.parent.exists() and not dst.parent.is_dir()):
                reason = "Destino ocupado"
            else:
                taken.add(dst)
        plan.append(dict(file=item["file"], to="" if reason else dst.relative_to(root).as_posix(),
                         reason=reason, modified=item["modified"]))
    return plan


def organize(root, paths, database, confirmed=None):
    with _scan_lock:
        plan = genre_plan(root, paths, database)
        if confirmed is None:
            return {"plan": plan}
        if confirmed != plan:
            raise ValueError("A biblioteca mudou. Confira a prévia novamente.")
        moved, errors = [], []
        with closing(connect(database)) as db:
            for item in plan:
                if not item["to"]:
                    continue
                src, dst = root / item["file"], root / item["to"]
                try:
                    dst.parent.mkdir(exist_ok=True)
                    if dst.parent.resolve() != dst.parent or src.is_symlink():
                        raise ValueError("Caminho inválido.")
                    # Reserve the destination without replacing an existing file.
                    os.link(src, dst)
                    try:
                        with db:
                            for table in ("membership", "analysis", "edits"):
                                db.execute(f"DELETE FROM {table} WHERE path=?", (str(dst),))
                                db.execute(f"UPDATE {table} SET path=? WHERE path=?", (str(dst),str(src)))
                            db.execute("DELETE FROM tracks WHERE root=? AND file=?", (str(root), item["to"]))
                            db.execute("UPDATE tracks SET file=? WHERE root=? AND file=?",
                                       (item["to"], str(root), item["file"]))
                            src.unlink()
                    except Exception:
                        if not src.exists():
                            os.link(dst, src)
                        dst.unlink()
                        raise
                    moved.append(item)
                except (OSError, ValueError, sqlite3.Error) as exc:
                    errors.append(f"{src.name} — {exc}")
        return {"moved": moved, "errors": errors}
