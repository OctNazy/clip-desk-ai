"""Speech to text for the whole video. Finished chunks are cached, so a retry does not pay twice."""
import json
import subprocess
from pathlib import Path

import numpy as np

from . import ai, config, media

MOCK = ("so last week I tried to fix my own bike. how hard can it be? I took the whole wheel apart. "
        "then I looked down and wait, there was one screw left. I still do not know where it goes!").split()


def _mock_words(video: Path) -> list[list]:
    length, words, t, i = media.duration(video), [], .3, 0
    while t < length - .5:
        words.append([round(t, 2), round(t + .32, 2), MOCK[i % len(MOCK)]])
        i += 1
        t += .4 if i % 23 else 2.2              # a long pause now and then, to exercise pause removal
    return words


def _chunks(video: Path, folder: Path) -> list[Path]:
    done = folder / "complete"
    if not done.exists():                       # an interrupted split is started again
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1",
                        "-ar", "16000", "-b:a", "32k", "-f", "segment", "-segment_time",
                        str(config.AUDIO_CHUNK_SECONDS), str(folder / "chunk_%04d.mp3")], check=True)
        done.touch()
    return sorted(folder.glob("chunk_*.mp3"))


def _local_model():
    from faster_whisper import WhisperModel  # optional dependency: requirements-local.txt
    device = config.LOCAL_WHISPER_DEVICE
    return WhisperModel(config.LOCAL_WHISPER_MODEL, device=device, compute_type="int8" if device == "cpu" else "float16")


def _local(model, path: Path, offset: float) -> list[list]:
    # ffmpeg decodes the audio here, because faster-whisper's own decoder breaks with some PyAV versions
    pcm = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "pipe:1"], capture_output=True, check=True).stdout
    segments, _ = model.transcribe(np.frombuffer(pcm, np.float32), language=config.SPEECH_LANG or None, word_timestamps=True,
                                   vad_filter=True, condition_on_previous_text=False)
    return [[round(offset + w.start, 2), round(offset + w.end, 2), w.word.strip()]
            for s in segments if not (s.no_speech_prob > .65 and s.avg_logprob < -1)
            for w in s.words or [] if w.word.strip() and w.end > w.start]


def join_hyphens(words: list[list]) -> list[list]:
    """Whisper returns "well-known" as "well" and "-known": glue such pieces back."""
    out = []
    for start, end, text in words:
        if out and len(text) > 1 and text[0] == "-" and text[1].isalnum() and start - out[-1][1] < .3:
            out[-1] = [out[-1][0], end, out[-1][2] + text]
        else:
            out.append([start, end, text])
    return out


def transcribe(video: Path, work: Path, log=lambda m: None) -> list[list]:
    """Words as [start, end, word]."""
    if config.MOCK_AI:
        return _mock_words(video)
    words, model = [], None
    chunks = _chunks(video, work / "audio")
    for i, path in enumerate(chunks):
        cache = path.with_suffix(".json")
        if not cache.exists():
            log(f"speech to text, part {i + 1} of {len(chunks)}")
            offset = i * config.AUDIO_CHUNK_SECONDS
            if config.WHISPER_BACKEND == "local":
                model = model or _local_model()
                part = _local(model, path, offset)
            else:
                part = ai.transcribe(path, offset)
            cache.write_text(json.dumps(part, ensure_ascii=False))
        words += json.loads(cache.read_text())
    return join_hyphens(words)
