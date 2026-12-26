"""Start the website and the worker together:  python run.py"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load_env() -> None:
    """Read .env; variables that are already set win."""
    file = ROOT / ".env"
    if not file.is_file():
        sys.exit("Copy .env.example to .env first.")
    for line in file.read_text().splitlines():
        key, eq, value = line.partition("=")
        if eq and not line.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


if __name__ == "__main__":
    load_env()
    port = os.environ.get("PORT", "8000")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())      # so "finally" also runs on a normal kill
    jobs = [subprocess.Popen([sys.executable, "-m", *args], cwd=ROOT) for args in
            (["app.worker"], ["uvicorn", "app.web:app", "--host", "127.0.0.1", "--port", port])]
    try:
        while all(job.poll() is None for job in jobs):
            time.sleep(.5)
    except KeyboardInterrupt:
        pass
    finally:
        for job in jobs:
            job.terminate()
        for job in jobs:
            job.wait()
