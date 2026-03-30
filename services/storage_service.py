import json
from pathlib import Path
from typing import Any


def load_json(path: str | Path, default: Any = None):
    p = Path(path)
    if not p.exists():
        return {} if default is None else default

    try:
        with p.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {} if default is None else default


def save_json(path: str | Path, data: Any):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    with p.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
