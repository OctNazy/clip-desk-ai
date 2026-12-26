"""Print a line for CLIPDESK_USERS:  python scripts/hash_password.py anna"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.auth import hash_password  # noqa: E402

name = sys.argv[1] if len(sys.argv) > 1 else input("Login: ")
print(f"{name}:{hash_password(getpass.getpass('Password: '))}")
