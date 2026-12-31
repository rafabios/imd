import math
import wave

import pytest

import imd_v2


def create_tone(path,duration=3):
    rate=22050
    with wave.open(str(path),"wb") as stream:
        stream.setparams((1,2,rate,0,"NONE",""))
        stream.writeframes(b"".join(int(10000*math.sin(2*math.pi*440*t/rate)).to_bytes(2,"little",signed=True)
                                  for t in range(rate*duration)))


def test_export_creates_bounded_wav_and_preserves_source(tmp_path,monkeypatch):
    root=tmp_path/"Music"
    root.mkdir()
    source=root/"Original.wav"
    create_tone(source)
    before=source.read_bytes()
    result=imd_v2.export_clip(root,"Original.wav",.5,1.5)
    destination=root/result["file"]
    assert destination.parent==root/"Exports"
    assert destination.name.startswith("Original_")
    assert result["duration"]==1.0
    with wave.open(str(destination),"rb") as stream:
        assert stream.getsampwidth()==3
        assert abs(stream.getnframes()/stream.getframerate()-1)<.02
    assert source.read_bytes()==before
    another=imd_v2.export_clip(root,"Original.wav",.5,1.5)
    assert another["file"]!=result["file"]


@pytest.mark.parametrize("start,end",[(-1,1),(1,1),(2,1),(0,.1),(0,3601),(float("nan"),1)])
def test_clip_export_rejects_invalid_ranges(tmp_path,start,end):
    root=tmp_path/"Music"
    root.mkdir()
    create_tone(root/"song.wav",duration=1)
    with pytest.raises(ValueError):
        imd_v2.export_clip(root,"song.wav",start,end)


def test_clip_export_rejects_paths_outside_library(tmp_path):
    root=tmp_path/"Music"
    root.mkdir()
    outside=tmp_path/"secret.wav"
    create_tone(outside)
    with pytest.raises(ValueError):
        imd_v2.export_clip(root,"../secret.wav",0,1)

