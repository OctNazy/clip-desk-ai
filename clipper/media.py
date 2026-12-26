"""Thin wrappers around ffprobe and yt-dlp."""
import subprocess
import sys
from pathlib import Path


def duration(path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def check_streams(path) -> None:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.split()
    for kind in ("video", "audio"):
        if not any(line.startswith(kind) for line in out):
            raise ValueError(f"The file has no {kind} track")


def download(url: str, folder: Path) -> Path:
    """Any site supported by yt-dlp, up to 1080p."""
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "yt_dlp", "--no-playlist", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
                    "--merge-output-format", "mp4", "-o", str(folder / "source.%(ext)s"), "--no-part", "--", url],
                   check=True)
    files = sorted(folder.glob("source.*"))
    if not files:
        raise RuntimeError("yt-dlp downloaded nothing")
    return files[0]
