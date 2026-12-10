"""Explicitly choose one local AD1204U; there is no built-in owner/device ID."""
import json
import re
from pathlib import Path

def configured_mac():
    target = Path(__file__).parent / "private" / "target.json"
    if not target.is_file():
        return ""
    if target.stat().st_size > 1024:
        raise ValueError("Invalid local target file")
    cfg=json.loads(target.read_text(encoding="utf-8-sig"))
    addr=cfg.get("mac") if isinstance(cfg,dict) else None
    if not isinstance(addr,str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}",addr):
        raise ValueError("Invalid local target address")
    normalized=addr.upper()
    if normalized in {"00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF"}:
        raise ValueError("Placeholder address is not a device selection")
    return normalized

def require_target(addr):
    if not addr:
        raise SystemExit("First set mac in the ignored file private/target.json")
    return addr
