FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libsndfile1 curl ca-certificates unzip procps \
  && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://deno.land/install.sh | sh
ENV PATH="/root/.deno/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    IMD_DOCKER=1

COPY requirements.txt config.sample.yaml ./
RUN python -c "import yaml; p='/app/config.yaml'; c=yaml.safe_load(open(p,encoding='utf-8')); c['paths']['music_dir']='/root/Music/IMD'; c['paths']['state_dir']='/root/.local/state/IMD Insane Music Downloader'; c['conversion']['music_dir']='/root/Music/IMD'; yaml.safe_dump(c,open(p,'w',encoding='utf-8'),sort_keys=False)"
RUN python -c "import yaml; p='/app/config.yaml'; c=yaml.safe_load(open(p,encoding='utf-8')); c['paths']['music_dir']='/root/Music/IMD'; c['paths']['state_dir']='/root/.local/state/IMD Insane Music Downloader'; c['conversion']['music_dir']='/root/Music/IMD'; yaml.safe_dump(c,open(p,'w',encoding='utf-8'),sort_keys=False)"
RUN python -m pip install --upgrade pip && pip install --no-cache-dir -r requirements.txt

COPY app_server.py audio_analysis.py google_sheets.py imd_launcher.py imd_paths.py imd_library.py imd_music.py imd_v2.py music_downloader.py row_selection.py ./
COPY web ./web
COPY vendor ./vendor

EXPOSE 8765
VOLUME ["/root/Music/IMD", "/root/.local/state"]

CMD ["python", "imd_launcher.py", "--no-browser", "--host", "0.0.0.0", "--port", "8765"]

