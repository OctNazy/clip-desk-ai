"""Cheap per-second signals: loudness (RMS) and motion.

Motion is the mean difference between tiny 48x28 grey frames, two per second, so an hour of video
can be scanned on a small server. The file is read in 5-minute blocks to keep memory flat.
"""
import math
import subprocess

import numpy as np

BLOCK = 300
RATE = 16000
PIXELS = 48 * 28


def _read(path, start, length, args) -> bytes:
    return subprocess.check_output(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", str(start), "-i", str(path),
                                    "-t", str(length), *args, "pipe:1"])


def scan(path, duration: float, log=lambda m: None) -> tuple[list[float], list[float]]:
    motion, volume = [], []
    total = max(1, math.ceil(duration - .04))
    for start in range(0, total, BLOCK):
        length = min(BLOCK, duration - start)
        log(f"motion and sound, minute {start // 60} of {total // 60}")
        audio = np.frombuffer(_read(path, start, length, ["-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le"]), "<f4")
        video = np.frombuffer(_read(path, start, length, ["-an", "-vf", "fps=2,scale=48:28", "-pix_fmt", "gray",
                                                          "-f", "rawvideo"]), np.uint8)
        video = video[:len(video) // PIXELS * PIXELS].reshape(-1, PIXELS)
        delta = np.abs(np.diff(video.astype(np.int16), axis=0)).mean(axis=1) if len(video) > 1 else []
        for i in range(math.ceil(length)):
            part = audio[i * RATE:(i + 1) * RATE]
            volume.append(float(np.sqrt(np.mean(part ** 2))) if len(part) else 0.0)
            motion.append(float(np.mean(delta[2 * i:2 * i + 2])) if 2 * i < len(delta) else 0.0)
    return motion, volume
