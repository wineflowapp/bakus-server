import json
import os
import uuid
from pathlib import Path
from datetime import datetime, timedelta
from typing import Any, Dict

from services.api_client import validate_license

CACHE_PATH = Path("config/license_cache.json")


def get_pc_id() -> str:
    return str(uuid.getnode())


def load_license_cache() -> Dict[str, Any]:
    if not CACHE_PATH.exists():
        return {}
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_license_cache(data: dict) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _dev_bypass_enabled() -> bool:
    value = os.getenv("WINEFLOW_DEV_BYPASS", "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _build_cache_success(cache: Dict[str, Any], message: str = "Licença validada por cache") -> Dict[str, Any]:
    return {
        "ok": True,
        "message": message,
        "cached": True,
        "winery_name": cache.get("winery_name", ""),
        "valid_until": cache.get("valid_until", ""),
        "support_email": cache.get("support_email", ""),
        "adega_id": cache.get("adega_id", ""),
    }


def _build_dev_success(adega_id: str, pc_id: str) -> Dict[str, Any]:
    today = datetime.now()
    valid_until = (today + timedelta(days=30)).strftime("%Y-%m-%d")
    result = {
        "ok": True,
        "message": "Licença validada em modo teste",
        "dev_bypass": True,
        "winery_name": "Modo Teste",
        "valid_until": valid_until,
        "support_email": "",
    }
    cache = {
        "adega_id": adega_id,
        "pc_id": pc_id,
        "valid_until": valid_until,
        "winery_name": "Modo Teste",
        "support_email": "",
        "last_validation": today.strftime("%Y-%m-%d"),
    }
    save_license_cache(cache)
    return result


def validate_online(adega_id: str, pin_code: str) -> Dict[str, Any]:
    """
    Tenta validar online.
    Se falhar a ligação, tenta automaticamente a cache.
    Se WINEFLOW_DEV_BYPASS=1 estiver definido, entra em modo teste.
    """
    pc_id = get_pc_id()

    if _dev_bypass_enabled():
        result = _build_dev_success(adega_id, pc_id)
        print("RESULTADO ONLINE = DEV BYPASS", result)
        return result

    try:
        result = validate_license(adega_id, pin_code, pc_id)
    except Exception as e:
        result = {"ok": False, "message": f"Erro de ligação: {e}"}

    print("RESULTADO ONLINE =", result)

    if result.get("ok"):
        cache = {
            "adega_id": adega_id,
            "pc_id": pc_id,
            "valid_until": result.get("valid_until", ""),
            "winery_name": result.get("winery_name", ""),
            "support_email": result.get("support_email", ""),
            "last_validation": datetime.now().strftime("%Y-%m-%d"),
        }
        save_license_cache(cache)
        return result

    cache_result = validate_with_cache()
    if cache_result.get("ok"):
        cache_result["message"] = f"{cache_result.get('message', 'Licença validada por cache')} (sem ligação ao servidor)"
        return cache_result

    return result


def validate_with_cache(max_days_offline: int = 7) -> Dict[str, Any]:
    cache = load_license_cache()
    if not cache:
        return {"ok": False, "message": "Sem cache de licença"}

    last_val = cache.get("last_validation")
    if not last_val:
        return {"ok": False, "message": "Cache inválida"}

    cache_pc_id = str(cache.get("pc_id", ""))
    current_pc_id = get_pc_id()
    if cache_pc_id and cache_pc_id != current_pc_id:
        return {"ok": False, "message": "Cache pertence a outro computador"}

    try:
        dt = datetime.strptime(last_val, "%Y-%m-%d")
    except Exception:
        return {"ok": False, "message": "Data de cache inválida"}

    if datetime.now() - dt <= timedelta(days=max_days_offline):
        return _build_cache_success(cache)

    return {"ok": False, "message": "Cache expirada, precisa de internet"}


def get_license_info() -> Dict[str, Any]:
    cache = load_license_cache()

    return {
        "winery_name": cache.get("winery_name", "—"),
        "valid_until": cache.get("valid_until", "—"),
        "support_email": cache.get("support_email", "—"),
        "adega_id": cache.get("adega_id", "—"),
    }
