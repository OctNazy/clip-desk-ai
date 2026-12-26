"""One ffmpeg call per clip: join the parts, make the vertical frame, add the title and captions."""
import os
import subprocess
import tempfile
from pathlib import Path

from .captions import CAPTION_Y, overlay_input, title_image
from .layout import layout_filters


def render(source, parts, destination: Path, cues=(), title="", layout=None) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    base = parts[0][0]
    filters, streams = [], []
    for i, (start, end) in enumerate(parts):
        window = f"start={start - base:.3f}:end={end - base:.3f}"
        filters += [f"[0:v:0]trim={window},setpts=PTS-STARTPTS[v{i}]",
                    f"[0:a:0]atrim={window},asetpts=PTS-STARTPTS[a{i}]"]
        streams.append(f"[v{i}][a{i}]")
    filters.append("".join(streams) + f"concat=n={len(parts)}:v=1:a=1[cut][audio]")
    filters += layout_filters(layout, bool(title))
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        temp = Path(temp)
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(base),
               "-t", str(parts[-1][1] - base + .1), "-i", str(source)]
        video, n = "[out]", 1
        if title:
            title_image(title, temp / "title.png")
            cmd += ["-i", str(temp / "title.png")]
            filters.append(f"{video}[{n}:v]overlay=0:0:eof_action=repeat[titled]")
            video, n = "[titled]", n + 1
        if cues:
            cmd += ["-f", "concat", "-safe", "0", "-i", str(overlay_input(cues, temp))]
            filters.append(f"{video}[{n}:v]overlay=0:{CAPTION_Y}:eof_action=pass[captioned]")
            video = "[captioned]"
        out = temp / "clip.mp4"
        cmd += ["-filter_complex", ";".join(filters), "-map", video, "-map", "[audio]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)]
        done = subprocess.run(cmd, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f"ffmpeg failed: {done.stderr.strip()[-400:]}")
        os.replace(out, destination)        # a half-written file never becomes visible
    return destination
