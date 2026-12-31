import wave
from unittest.mock import Mock

import numpy as np
import pytest

import imd_library as library
from imd_music import RATE, descriptors, musical_key, tempo
from audio_analysis import resolve_media_binary


def test_cache_and_edits_are_independent(tmp_path):
    folder = tmp_path / "music"
    folder.mkdir()
    path = folder / "Song.mp3"
    path.write_bytes(b"original")
    db = tmp_path / "index.db"
    compute = Mock(return_value={"bpm": 130, "key": "A menor", "waveform": [4, 9]})
    assert not library.saved_analysis(path, db, compute)["cached"]
    library.save_edits(path, {"author":"Ana", "genre":"Psy", "kind":"Loop"}, db)
    row = library.scan(folder, db)[0]
    assert row["genre"] == "Psy" and row["author"] == "Ana" and row["kind"] == "Loop"
    assert row["bpm"] == 130 and row["key"] == "A menor"
    assert library.saved_analysis(path, db, compute)["cached"]
    assert compute.call_count == 1 and path.read_bytes() == b"original"
    library.save_edits(path, {}, db)
    assert not library.scan(folder, db)[0]["edited"]
    path.write_bytes(b"replacement")
    assert not library.scan(folder, db)[0]["analyzed"]
    assert not library.saved_analysis(path, db, compute)["cached"]
    assert compute.call_count == 2
    with pytest.raises(ValueError):
        library.save_edits(path, {"file": "other.mp3"}, db)


def test_silence_and_minor_key():
    assert tempo(np.zeros(1000)) is None
    assert musical_key(np.zeros(12)) is None
    chroma = np.zeros(12)
    chroma[[9, 0, 4]] = [10, 6, 7]
    assert musical_key(chroma) == "A menor"


@pytest.mark.parametrize("bpm", [90, 120, 138])
def test_synthetic_major_chord(tmp_path, bpm):
    try:
        resolve_media_binary("ffmpeg")
    except RuntimeError:
        pytest.skip("FFmpeg required")
    path = tmp_path / "chord.wav"
    t = np.arange(RATE * 16) / RATE
    y = sum(np.sin(2*np.pi*t*f) for f in [261.63,329.63,392]) * .11
    y += np.sin(2*np.pi*90*t) * np.exp(-42*(t%(60/bpm))) * .6
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        stream.writeframes((y*32000).astype("<i2").tobytes())
    result = descriptors(path, 16)
    assert result["bpm"] == bpm
    assert result["key"] == "C maior"
    assert len(result["waveform"]) == 1200
    assert max(result["waveform"]) == 255

