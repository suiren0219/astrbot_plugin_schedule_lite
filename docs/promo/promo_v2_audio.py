"""课表 Lite 宣传片的离线配音、配乐和 30 fps 时间轴。"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import wave
from xml.sax.saxutils import escape

import numpy as np


SR, FPS = 48_000, 30
FRAME = SR // FPS
RATE = 1

# 文案、音色和路径只作为 JSON 数据传入。PowerShell 不读配置，也不连接扬声器。
_SPEECH = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
try {
    $job = [Console]::In.ReadToEnd() | ConvertFrom-Json
    Add-Type -AssemblyName System.Speech
    $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $s.SelectVoice($job.voice)
    if ($s.Voice.Name -ne $job.voice -or $s.Voice.Culture.Name -ne 'zh-CN') {
        throw 'An installed zh-CN voice is required.'
    }
    $s.Rate = $job.rate
    foreach ($clip in $job.clips) {
        $s.SetOutputToWaveFile($clip.path)
        $s.SpeakSsml($clip.ssml)
        $s.SetOutputToNull()
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.GetBaseException().Message)
    exit 1
} finally {
    if ($s) { $s.Dispose() }
}
"""


def _ssml(text: str) -> str:
    text = escape(text.strip())
    for name, reading in (("Lite", "莱特"), ("AstrBot", "阿斯特博特"), ("AI", "A I")):
        text = re.sub(rf"(?ai)\b{name}\b", reading, text)
    # 屏幕保留指令原文，旁白按中文习惯读出命令及分钟数。
    text = text.replace("/课表", "课表").replace("提醒 15", "提醒 十五")
    text = re.sub(r"课表\s*在上", '课表<break time="85ms"/>在上', text)
    return ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xml:lang="zh-CN">{text}</speak>')


def _speech(lines: list[str], output: Path, voice: str) -> list[Path]:
    paths, pending = [], {}
    for line in lines:
        ssml = _ssml(line)
        key = hashlib.sha256(f"{voice}\0{RATE}\0{ssml}".encode()).hexdigest()[:20]
        path = output / f"voice-{key}.wav"
        paths.append(path)
        if not path.exists():
            pending[path] = ssml
    if not pending:
        return paths

    # 只为未命中的句子启动一次 SAPI，成功后才让新 WAV 进入缓存。
    temp = {p: p.with_suffix(f".{os.getpid()}.wav") for p in pending}
    clips = [{"ssml": text, "path": str(temp[p].resolve())} for p, text in pending.items()]
    data = json.dumps(dict(voice=voice, rate=RATE, clips=clips)).encode("ascii")
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SPEECH],
            input=data, capture_output=True, timeout=120,
        )
        if result.returncode:
            raise RuntimeError(f"离线配音失败（{voice}）：{result.stderr.decode('utf-8', 'replace').strip()}")
        for path, wav in temp.items():
            wav.replace(path)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"无法生成离线旁白（{voice}）：{exc}") from exc
    finally:
        for wav in temp.values():
            wav.unlink(missing_ok=True)
    return paths


def _read_voice(path: Path) -> np.ndarray:
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
                raise ValueError("需要单声道 16 位 PCM")
            rate, count = wav.getframerate(), wav.getnframes()
            x = np.frombuffer(wav.readframes(count), "<i2").astype(np.float32) / 32768
            if len(x) != count or not rate:
                raise ValueError("文件不完整")
    except (OSError, EOFError, wave.Error, ValueError) as exc:
        raise RuntimeError(f"旁白缓存无法读取，请移除后重试：{path}（{exc}）") from exc

    active = np.flatnonzero(np.abs(x) > 0.003)
    if not active.size:
        raise RuntimeError(f"未合成可听人声：{path}")
    x = x[max(0, active[0] - rate // 40):active[-1] + rate // 20 + 1]
    t = np.arange(round(len(x) * SR / rate)) * (rate / SR)
    x = np.interp(t, np.arange(len(x)), x).astype(np.float32)
    # 各句响度接近，柔和压低个别爆破音峰值。
    x *= 0.105 / np.sqrt(np.mean(x * x))
    return 0.9 * np.tanh(x / 0.9)


def _music(duration: float, scenes: list[float]) -> np.ndarray:
    """120 BPM，D 大调。每拍 15 帧，提示音跟随实际分幕落点。"""
    track = np.zeros((round(duration * SR), 2), np.float32)
    chords = (  # 低音、电钢琴三音和弦、拨弦色彩音
        (38, 54, 57, 62, 64), (37, 52, 57, 61, 66), (35, 54, 57, 62, 66), (31, 55, 59, 62, 66),
        (42, 54, 57, 62, 69), (40, 55, 59, 62, 66), (43, 55, 59, 62, 64), (33, 52, 57, 61, 71),
    )

    def put(at, sound, level, pan=0.0):
        i = round(at * SR)
        block = track[i:i + len(sound)]
        s = sound[:len(block)] * level
        block[:, 0] += s * (1 - pan)
        block[:, 1] += s * (1 + pan)

    def tone(at, midi, length, level, pan=0.0, bright=0.22):
        t = np.arange(round(length * SR), dtype=np.float32) / SR
        phase = 2 * np.pi * 440 * 2 ** ((midi - 69) / 12) * t
        env = np.minimum(1, t * 220) * np.exp(-5 * t / length)
        bell = np.sin(2.01 * phase) + 0.35 * np.sin(3 * phase)
        put(at, env * (np.sin(phase) + bright * np.exp(-13 * t) * bell), level, pan)

    rng = np.random.default_rng(120)
    t = np.arange(SR // 5, dtype=np.float32) / SR
    kick = np.sin(2 * np.pi * 56 * t + 9 * (1 - np.exp(-46 * t))) * np.exp(-24 * t)
    tick = np.diff(rng.standard_normal(len(t) + 1)) * np.exp(-85 * t)
    rim = (0.22 * rng.standard_normal(len(t)) + np.sin(2 * np.pi * 440 * t)) * np.exp(-44 * t)
    beats = round(duration * 2)
    for beat in range(beats):
        at, step, bar = beat * 0.5, beat % 4, beat // 4
        chord = chords[bar % len(chords)] if beat < beats - 2 else chords[0]
        if at in scenes or beat == beats - 2:
            tone(at + 0.02, chord[2] + 12, 0.38, 0.46, -0.22, 0.42)
            tone(at + 0.15, chord[3] + 12, 0.6, 0.38, 0.22, 0.42)
        if step == 0 or beat == beats - 2:
            for j, note in enumerate(chord[1:4]):
                tone(at + 0.014 * j, note, 1.9, 0.34, (j - 1) * 0.22)
        if beat >= beats - 2:
            continue
        if step % 2 == 0:
            tone(at, chord[0], 0.92, 0.44)
            put(at, kick, 0.56)
        else:
            put(at, rim, 0.19, 0.1)
        put(at + 0.25, tick, 0.095 if step % 2 else 0.065, -0.26)
        if step != 3 or bar % 2:
            note = chord[(2, 4, 3, 1)[step]]
            tone(at + (0.25 if step != 2 else 0), note + 12, 0.47, 0.24, (-1)**step * 0.32, 0.6)

    track *= 0.022 / np.sqrt(np.mean(track * track))
    track[-SR // 2:] *= np.linspace(1, 0, SR // 2)[:, None]
    return track


def build_audio(lines: list[str], output: Path, voice: str) -> tuple[Path, list[tuple[float, float]], list[float]]:
    """返回混音 WAV、每句起止秒和六幕边界秒。所有时间均从全片第 0 帧计。"""
    if len(lines) != 12 or any(not isinstance(s, str) or not s.strip() for s in lines):
        raise ValueError("需要 12 句非空字幕，每幕两句")
    if not voice or not voice.strip():
        raise ValueError("请指定已安装的中文 SAPI 语音名称")
    output.mkdir(parents=True, exist_ok=True)
    clips = [_read_voice(p) for p in _speech(lines, output, voice)]
    spans, scenes = [], [0.0]
    cursor = 0
    for i, clip in enumerate(clips):
        start = cursor + (14 if i == 0 else 9)
        cursor = start + (len(clip) + FRAME - 1) // FRAME
        spans.append((start, cursor))
        if i % 2:
            tail = 27 if i == len(clips) - 1 else 9
            cursor = (cursor + tail + 14) // 15 * 15
            scenes.append(cursor / FPS)

    mix = _music(scenes[-1], scenes)
    ramp = np.linspace(1, 0.56, 4 * FRAME, dtype=np.float32)[:, None]
    for clip, (start, end) in zip(clips, spans):
        a, b = start * FRAME, end * FRAME
        mix[a - len(ramp):a] *= ramp
        mix[a:b] *= ramp[-1]
        mix[b:b + len(ramp)] *= ramp[::-1]
        mix[a:a + len(clip)] += clip[:, None]
    mix *= min(1.0, 0.84 / np.max(np.abs(mix)))
    target = output / "mix.wav"
    with wave.open(str(target), "wb") as wav:
        wav.setparams((2, 2, SR, 0, "NONE", "not compressed"))
        wav.writeframes(np.rint(mix * 32767).astype("<i2").tobytes())
    return target, [(a / FPS, b / FPS) for a, b in spans], scenes
