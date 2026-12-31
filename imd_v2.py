"""Read-only discovery, playback and analysis for the local v2 panel."""
import math
import re
import threading
from functools import lru_cache
from pathlib import Path

from audio_analysis import AUDIO_EXTENSIONS, analyze_audio_file

VIDEO_ID = re.compile(r"[a-zA-Z0-9_-]{11}")
SPOTIFY = re.compile(r"https://open\.spotify\.com/(?:intl-[a-z]{2}/)?(?:embed/)?(track|album|playlist|artist)/([a-zA-Z0-9]{22})/?(?:\?[^#]*)?(?:#.*)?")
_analysis_slot = threading.Lock()
_search_slots = threading.BoundedSemaphore(3)


def youtube_results(query):
    import yt_dlp
    options = dict(quiet=True, no_warnings=True, extract_flat=True, skip_download=True,
                   socket_timeout=12, retries=1, extractor_retries=1, playlistend=5)
    with yt_dlp.YoutubeDL(options) as client:
        result = client.extract_info("ytsearch5:" + query, download=False)
        videos = []
        for item in (result or {}).get("entries") or []:
            if not item or not VIDEO_ID.fullmatch(item.get("id") or ""):
                continue
            videos.append({"id": item["id"], "title": item.get("title") or "Vídeo",
                           "channel": item.get("channel") or item.get("uploader") or "YouTube",
                           "duration": item.get("duration")})
    return {"ok": True, "kind": "youtube", "items": videos}


def search(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 300 or "\n" in value:
        raise ValueError("Digite um nome ou cole um link do Spotify.")
    value = value.strip()
    if not _search_slots.acquire(blocking=False):
        raise ValueError("Aguarde a busca anterior terminar.")
    try:
        match = SPOTIFY.fullmatch(value)
        if match:
            from music_downloader import spotify_embed_fetch_collection
            url = "https://open.spotify.com/" + "/".join(match.groups())
            collection = spotify_embed_fetch_collection(url, write_cache=False) or {}
            return {"ok": True, "kind": "spotify", "title": collection.get("name"),
                    "partial": bool(collection.get("partial_possible")),
                    "items": [{"title": t["title"], "channel": t.get("artist") or ""}
                              for t in collection.get("tracks", []) if t.get("title")]}
        if "://" in value:
            raise ValueError("Use um link de vídeo do YouTube, faixa do SoundCloud ou coleção do Spotify.")
        return youtube_results(value)
    finally:
        _search_slots.release()


def library(root, database=None):
    from imd_library import scan
    return scan(root, database)


def local_file(root, name):
    if not name or ":" in name or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError("Arquivo inválido.")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or path.suffix.lower() not in AUDIO_EXTENSIONS or not path.is_file():
        raise ValueError("Arquivo indisponível na biblioteca.")
    return path


@lru_cache(maxsize=128)
def _analyze(path, size, modified):
    return analyze_audio_file(path)


def full_analysis(path):
    from imd_music import descriptors
    report = analyze_audio_file(path)
    report.update(descriptors(path, report.get("duration_seconds")))
    return report


def analyze(path, database=None):
    stat = path.stat()
    with _analysis_slot:
        if database:
            from imd_library import saved_analysis
            return saved_analysis(path, database, full_analysis)
        return _analyze(path, stat.st_size, stat.st_mtime_ns)


def byte_range(value, size):
    if not value:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value)
    if not match or not any(match.groups()):
        raise ValueError
    first, last = match.groups()
    start = int(first) if first else max(0, size - int(last))
    end = min(int(last), size - 1) if first and last else size - 1
    if start > end:
        raise ValueError
    return start, end

def serve_audio(handler, path):
    import mimetypes
    import os
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        requested = handler.headers.get("Range")
        try:
            start, end = byte_range(requested, size)
        except ValueError:
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{size}")
            handler.end_headers()
            return
        length = end - start + 1
        handler.send_response(206 if requested else 200)
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        handler.send_header("Content-Length", str(length))
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
        handler.send_header("Cache-Control", "no-store")
        if requested:
            handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        handler.end_headers()
        stream.seek(start)
        while length:
            chunk = stream.read(min(length, 65536))
            if not chunk:
                break
            handler.wfile.write(chunk)
            length -= len(chunk)

def google_csv(link, limit):
    import requests
    from urllib.parse import urljoin, urlparse
    from google_sheets import normalize_google_sheet_csv_url

    if not isinstance(link, str) or not re.fullmatch(
        r"https://docs\.google\.com/spreadsheets/d/(?:e/)?[\w-]+(?:/[^?#]*)?(?:[?#].*)?", link.strip()
    ):
        raise ValueError("Cole o link de uma planilha do Google Sheets.")
    url = normalize_google_sheet_csv_url(link.strip())
    for _ in range(5):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443) or not (
            parsed.hostname == "docs.google.com" or (parsed.hostname or "").endswith(".googleusercontent.com")
        ):
            break
        with requests.get(url, stream=True, timeout=18, allow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            response.raise_for_status()
            if "html" in response.headers.get("Content-Type", "").lower():
                break
            data = bytearray()
            for part in response.iter_content(65536):
                if len(data) + len(part) > limit:
                    raise ValueError("A planilha excede 25 MB. Divida a lista em arquivos menores.")
                data.extend(part)
            return bytes(data)
    raise ValueError("A planilha exige login. Exporte como CSV ou XLSX e arraste o arquivo aqui.")


def export_clip(root, name, start, end):
    import os
    import subprocess
    import uuid
    from imd_music import resolve_media_binary
    if isinstance(start, bool) or isinstance(end, bool):
        raise ValueError("Marque os pontos A e B na forma de onda.")
    try:
        start, end = float(start), float(end)
    except (ValueError, TypeError):
        raise ValueError("Marque os pontos A e B na forma de onda.")
    if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
        raise ValueError("O ponto B precisa estar depois do ponto A.")
    if end-start < .25 or end-start > 3600:
        raise ValueError("Escolha um trecho entre 0,25 segundo e 1 hora.")
    path = local_file(root, name)
    destination_dir = root / "Exports"
    destination_dir.mkdir(exist_ok=True)
    if destination_dir.is_symlink() or not destination_dir.resolve().is_relative_to(root.resolve()):
        raise ValueError("A pasta de exportação não é segura.")
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", path.stem).strip(" .")[:140] or "Audio"
    stamp = f"{int(start*1000):09d}-{int(end*1000):09d}"
    from imd_library import read_metadata
    source_duration = read_metadata(path).get("duration")
    if source_duration is not None and end > source_duration + .05:
        raise ValueError("O ponto B passa do fim do áudio.")
    destination = destination_dir / f"{base}_{stamp}.wav"
    while os.path.lexists(destination):
        destination = destination_dir / f"{base}_{stamp}_{uuid.uuid4().hex[:8]}.wav"
    temporary = destination.with_name("."+destination.stem+"."+uuid.uuid4().hex+".part.wav")
    command = [resolve_media_binary("ffmpeg"), "-v", "error", "-nostdin", "-y", "-ss", f"{start:.6f}",
               "-i", str(path), "-t", f"{end-start:.6f}", "-vn", "-c:a", "pcm_s24le", str(temporary)]
    try:
        result = subprocess.run(command,capture_output=True,text=True,timeout=1800,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if result.returncode or not temporary.is_file() or temporary.stat().st_size < 256:
            raise RuntimeError("Não foi possível criar o trecho WAV. O áudio original ficou intacto.")
        os.link(temporary,destination)
        return {"file":destination.relative_to(root).as_posix(),"name":destination.name,"duration":round(end-start,3)}
    except (OSError,subprocess.SubprocessError) as exc:
        raise RuntimeError("Falha ao exportar o trecho WAV: "+str(exc)) from exc
    finally:
        temporary.unlink(missing_ok=True)
