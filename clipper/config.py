"""Engine settings. Everything comes from environment variables (see .env.example)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data")).resolve()

# Any OpenAI-compatible server works: Groq in the cloud, mlx_lm / llama.cpp / Ollama locally.
AI_BASE_URL = os.environ.get("AI_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
AI_API_KEY = os.environ.get("AI_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "openai/gpt-oss-120b")
VISION_MODEL = os.environ.get("VISION_MODEL", "")            # empty = skip the frame check

WHISPER_BACKEND = os.environ.get("WHISPER_BACKEND", "api")   # api | local (faster-whisper)
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "whisper-large-v3")
LOCAL_WHISPER_MODEL = os.environ.get("LOCAL_WHISPER_MODEL", "small")
LOCAL_WHISPER_DEVICE = os.environ.get("LOCAL_WHISPER_DEVICE", "cpu")     # cpu | cuda | mps (Apple, experimental)
SPEECH_LANG = os.environ.get("SPEECH_LANG", "")              # empty = detect automatically
TITLE_LANG = os.environ.get("TITLE_LANG", "English")

MOCK_AI = os.environ.get("MOCK_AI") == "1"                   # run the whole pipeline without any AI

AUDIO_CHUNK_SECONDS = 600       # keeps each upload under common 25 MB API limits
EDITORIAL_THRESHOLD = 4         # minimum editor score (0-5)

OUT_W, OUT_H, FPS = 1080, 1920, 30


def font_file() -> str:
    for name in (os.environ.get("CLIPDESK_FONT", ""),
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                 "C:/Windows/Fonts/arialbd.ttf"):
        if name and Path(name).is_file():
            return name
    raise ValueError("No bold font found. Set CLIPDESK_FONT to a .ttf file.")
