"""Without the website:  python -m clipper <link or file> [output folder]"""
import sys
from pathlib import Path

from .pipeline import analyse
from .render import render

if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    out = Path(sys.argv[2] if len(sys.argv) > 2 else "out")
    video, moments = analyse(sys.argv[1], out, lambda s, m: print(f"[{s}] {m}", flush=True))
    for i, m in enumerate(moments, 1):
        f = render(video, m["parts"], out / f"clip_{i:02d}.mp4", m["cues"], m["title"])
        print(f'{f}  {m["start"]:.0f}-{m["end"]:.0f}s  {m["title"]}')
