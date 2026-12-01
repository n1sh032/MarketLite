"""Load Windows user-protected configuration outside the checkout."""
import ctypes
from ctypes import wintypes
from io import StringIO
import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def load_local_config():
    profile = Path(os.environ.get("LOCALAPPDATA", ".")) / "MarketPilot"
    protected = profile / "settings.dpapi"
    if os.name != "nt" or not protected.exists():
        load_dotenv(Path.cwd() / ".env")
        return
    encrypted = protected.read_bytes()
    buffer = ctypes.create_string_buffer(encrypted)
    source = Blob(len(encrypted), ctypes.cast(buffer, ctypes.c_void_p))
    result = Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise RuntimeError("Windows could not unlock the MarketPilot settings for this user")
    try:
        values = dotenv_values(stream=StringIO(ctypes.string_at(result.data, result.size).decode("utf-8-sig")),
                               interpolate=False)
    finally:
        ctypes.memset(result.data, 0, result.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))
    for key, value in values.items():
        if value is not None and (key.startswith("MARKETPILOT_") or key in {"ALPACA_PAPER_API_KEY", "ALPACA_PAPER_API_SECRET"}):
            if key == "MARKETPILOT_DATABASE" and value != ":memory:":
                value = str(profile / value)
            os.environ.setdefault(key, value)
    os.environ.setdefault("MARKETPILOT_DATABASE", str(profile / "marketpilot.sqlite3"))
