"""Optional check of action moments: five frames go to a vision model."""
import base64
import subprocess

from . import ai, config

PROMPT = ("Five chronological frames of ONE video. Is there a distinct event on screen, or is somebody clearly showing "
          "an object? Ordinary talking and small pose changes are not events. Ignore text on screen, do not identify "
          'people. Answer only JSON: {"event": true or false, "title": "a literal description, 8-80 characters"}')


def check(video, start: float, end: float) -> str:
    """A title for the event, or an empty string if nothing happens."""
    content = []
    for i in range(5):
        jpg = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start + (end - start) * (i + .5) / 5),
                                       "-i", str(video), "-frames:v", "1", "-vf", "scale=512:-2", "-c:v", "mjpeg",
                                       "-f", "image2pipe", "pipe:1"])
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()}})
    content.append({"type": "text", "text": PROMPT})
    rows = ai.json_rows(ai.chat([{"role": "user", "content": content}], model=config.VISION_MODEL))
    answer = rows[0] if rows else {}
    title = " ".join(str(answer.get("title") or "").split())
    return title[:80] if answer.get("event") is True and len(title) >= 8 else ""
