import copy
import json
import threading
import yaml

import app_server


def test_conversion_is_blocked_during_download_or_library_batch(monkeypatch):
    monkeypatch.setattr(app_server, "active_task",
        lambda kind: app_server.BackgroundTask("x",kind,[],status="running")
        if kind in {"download",app_server.V2_BATCH} else None)
    result=app_server.start_conversion_task()
    assert not result["ok"] and "Aguarde" in result["error"]


def test_settings_page_exposes_local_conversion_presets_and_session():
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    html=(root/"web/v2/index.html").read_text(encoding="utf-8")
    script=(root/"web/v2/main.js").read_text(encoding="utf-8")
    assert 'id="settings-music-dir"' in html
    assert 'data-preset="voice"' in html and 'data-preset="sample"' in html and 'data-preset="music"' in html
    assert 'id="conversion-start"' in html and 'conversion/latest' in script
    assert 'id="settings-connect-youtube"' in html
    assert 'id="settings-disconnect-youtube"' in html


def test_v1_home_promotes_v2_with_direct_link():
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    html=(root/"web/index.html").read_text(encoding="utf-8")
    styles=(root/"web/styles.css").read_text(encoding="utf-8")
    assert 'class="v2-banner"' in html
    assert 'href="/v2/" class="v2-banner-button">Testar a V2' in html
    assert ".v2-banner" in styles


def test_saved_conversion_config_validates_and_preserves_other_sections(tmp_path,monkeypatch):
    source=app_server.read_yaml_file(app_server.SAMPLE_CONFIG_FILE)
    original=copy.deepcopy(source)
    monkeypatch.setattr(app_server,"CONFIG_FILE",tmp_path/"config.yaml")
    monkeypatch.setattr(app_server,"SAMPLE_CONFIG_FILE",app_server.SAMPLE_CONFIG_FILE)
    app_server.write_yaml_file(app_server.CONFIG_FILE,source)
    source["conversion"].update(enable=True,music_dir=str(tmp_path/"music"),
        source_format="flac",destination_format="wav",delete_source=True,dry_run=False)
    result=app_server.save_config(source)
    assert result["validation"]["ok"]
    loaded=app_server.read_yaml_file(app_server.CONFIG_FILE)
    assert loaded["conversion"]["source_format"]=="flac"
    assert loaded["conversion"]["delete_source"] is True
    assert loaded["source"]==original["source"]

