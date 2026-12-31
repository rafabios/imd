"""Streaming music descriptors for the IMD local player."""
import math
import subprocess
import sys

import numpy as np

from audio_analysis import resolve_media_binary

RATE = 11025
HOP = 110
NAMES = "C C# D D# E F F# G G# A A# B".split()
# Krumhansl-Kessler pitch-class profiles in tonic-relative order.
PROFILES = np.array([[6.35,2.23,3.48,2.33,4.38,4.09,2.52,5.19,2.39,3.66,2.29,2.88],
                     [6.33,2.68,3.52,5.38,2.60,3.53,2.54,4.75,3.98,2.69,3.34,3.17]])


def musical_key(chroma):
    if not chroma.sum() or (chroma > chroma.max() * .12).sum() < 3:
        return None
    centered = chroma - chroma.mean()
    if np.linalg.norm(centered) < .12 * np.linalg.norm(chroma):
        return None
    scores = []
    for mode, profile in zip(("maior", "menor"), PROFILES):
        profile = profile - profile.mean()
        for i, name in enumerate(NAMES):
            similarity = np.dot(centered, np.roll(profile, i)) / (np.linalg.norm(centered) * np.linalg.norm(profile))
            scores.append((similarity, f"{name} {mode}"))
    scores.sort(reverse=True)
    if scores[0][0] < .58 or scores[0][0] - scores[1][0] < .045:
        return None
    return scores[0][1]


def tempo(envelope):
    if len(envelope) < 600:
        return None
    x = np.maximum(envelope - np.median(envelope), 0.)
    if x.max() < 1e-5:
        return None
    x = np.minimum(x, max(np.percentile(x, 98), x.max()*.1))
    x -= x.mean()
    size = 1 << (2 * len(x) - 1).bit_length()
    ac = np.fft.irfft(abs(np.fft.rfft(x, size))**2)[:400]
    if ac[0] < 1e-8:
        return None
    ac /= ac[0]
    # Favor a steady pulse over a single strong transient or a subdivision.
    rate = 60 * RATE / HOP
    candidates = np.arange(65., 201., .1)
    periods = rate / candidates
    score = sum(np.interp(periods*n, np.arange(len(ac)), ac) / n for n in range(1, 5))
    score *= np.exp(-.25 * np.log2(candidates/120)**2)
    winner = score.argmax()
    if score[winner] < .32:
        return None
    return int(round(candidates[winner]))


def descriptors(path, duration):
    """Decode once in bounded blocks. Keep peaks and onset strength, not the PCM."""
    cmd = [resolve_media_binary("ffmpeg"), "-v", "error", "-nostdin", "-i", str(path),
           "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "pipe:1"]
    chroma = np.zeros(12)
    flux, peaks = [], []
    freqs = np.fft.rfftfreq(4096, 1/RATE)
    bins = np.where((freqs >= 55) & (freqs <= 2100))[0]
    pitch = (np.rint(69 + 12*np.log2(freqs[bins]/440)).astype(int) % 12)
    prior = np.zeros(257)
    tail = np.zeros(512-HOP, dtype=np.float32)
    window = np.hanning(512)
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0) as proc:
        try:
            while block := proc.stdout.read(HOP * 1000 * 4):
                samples = np.frombuffer(block, dtype="<f4")
                pcm = np.pad(samples, (0, (-len(samples)) % HOP))
                peaks.append(np.max(np.abs(pcm.reshape(-1, HOP)), axis=1))
                joined = np.concatenate([tail, pcm])
                tail = joined[-(512-HOP):]
                frames = np.lib.stride_tricks.sliding_window_view(joined, 512)[::HOP]
                spec = np.log1p(10*np.abs(np.fft.rfft(frames*window)))
                flux.append(np.maximum(0, np.diff(spec, axis=0, prepend=prior[None,:])).mean(axis=1))
                prior = spec[-1].copy()
                if len(samples) >= 4096:
                    notes = np.lib.stride_tricks.sliding_window_view(samples, 4096)[::2048]
                    mag = abs(np.fft.rfft(notes*np.hanning(4096)))
                    local = mag[:,bins]
                    mask = (local > mag[:,bins-1]) & (local > mag[:,bins+1])
                    mask &= local > local.max(axis=1, keepdims=True)*.10
                    chroma += np.bincount(pitch, weights=(local*mask).sum(axis=0), minlength=12)
        finally:
            if proc.poll() is None and sys.exc_info()[0]:
                proc.kill()
        if proc.wait() or not peaks:
            raise RuntimeError("Não foi possível decodificar a faixa.")
    peaks = np.concatenate(peaks)
    starts = np.linspace(0, len(peaks), min(1200, len(peaks)), endpoint=False, dtype=int)
    wave = np.maximum.reduceat(peaks, starts)
    wave = np.rint(255*np.sqrt(np.clip(wave/max(float(wave.max()), .00001),0,1))).astype(int)
    return {"waveform": wave.tolist(), "bpm": tempo(np.concatenate(flux)),
            "key": musical_key(chroma) if (duration or len(peaks)*HOP/RATE) >= 3 else None}

