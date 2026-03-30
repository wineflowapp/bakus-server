from __future__ import annotations

import json
import os
import re
from copy import deepcopy
import asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel


APP_TITLE = "BAKUS Mobile"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = int(os.getenv("BAKUS_MOBILE_PORT", "8765"))


# ---------------- data helpers ----------------

def get_default_data_path() -> Path:
    local = os.getenv("LOCALAPPDATA")
    if local:
        return Path(local) / "BAKUS" / "data.json"
    return Path.home() / "BAKUS" / "data.json"


DATA_PATH = Path(os.getenv("BAKUS_DATA_PATH", str(get_default_data_path())))


def get_mobile_config_path() -> Path:
    return DATA_PATH.with_name("mobile_link.json")


def load_mobile_config() -> Dict[str, Any]:
    path = get_mobile_config_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_access_code() -> str:
    cfg = load_mobile_config()
    code = str(
        cfg.get("access_code")
        or cfg.get("codigo_acesso")
        or cfg.get("pin_code")
        or cfg.get("mobile_code")
        or ""
    ).strip()
    state = {}
    try:
        state = load_state()
    except Exception:
        state = {}
    if not code and isinstance(state, dict):
        for key in ("access_code", "codigo_acesso", "mobile_code"):
            val = str(state.get(key) or "").strip()
            if val:
                code = val
                break
        if not code:
            mobile_link = state.get("mobile_link") if isinstance(state.get("mobile_link"), dict) else {}
            if isinstance(mobile_link, dict):
                code = str(
                    mobile_link.get("access_code")
                    or mobile_link.get("codigo_acesso")
                    or ""
                ).strip()
    return code



def get_access_entries() -> List[Dict[str, str]]:
    sources: List[Dict[str, Any]] = []
    cfg = load_mobile_config()
    if isinstance(cfg, dict):
        sources.append(cfg)
    try:
        st = load_state()
        if isinstance(st, dict):
            sources.append(st)
            mobile_link = st.get("mobile_link") if isinstance(st.get("mobile_link"), dict) else {}
            if isinstance(mobile_link, dict):
                sources.append(mobile_link)
    except Exception:
        pass

    entries: List[Dict[str, str]] = []
    seen: set[str] = set()

    def add_entry(role: str, label: str, code: Any) -> None:
        code_txt = str(code or "").strip()
        if not code_txt:
            return
        role_txt = "consulta" if str(role or "").strip().lower() == "consulta" else "worker"
        key = f"{role_txt}:{code_txt}"
        if key in seen:
            return
        seen.add(key)
        entries.append({
            "role": role_txt,
            "label": str(label or ("Consultor" if role_txt == "consulta" else "Adegueiro")).strip(),
            "code": code_txt,
        })

    for src in sources:
        profiles = src.get("profiles") if isinstance(src.get("profiles"), dict) else {}
        for role_key in ("worker", "consulta"):
            prof = profiles.get(role_key) if isinstance(profiles.get(role_key), dict) else {}
            add_entry(prof.get("role") or role_key, prof.get("label") or ("Consultor" if role_key == "consulta" else "Adegueiro"), prof.get("code"))
        access_profiles = src.get("access_profiles") if isinstance(src.get("access_profiles"), list) else []
        for item in access_profiles:
            if isinstance(item, dict):
                add_entry(item.get("role") or "worker", item.get("label") or "Adegueiro", item.get("code"))
        add_entry("worker", "Adegueiro", src.get("worker_code") or src.get("access_code"))
        add_entry("consulta", "Consultor", src.get("consulta_code"))

    return entries


def get_adega_identity(state: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    cfg = load_mobile_config()
    if state is None:
        try:
            state = load_state()
        except Exception:
            state = {}
    values = []
    if isinstance(cfg, dict):
        values.extend([
            cfg.get("adega_id"), cfg.get("winery_id"), cfg.get("adega_code"), cfg.get("winery_name")
        ])
    if isinstance(state, dict):
        values.extend([
            state.get("adega_id"), state.get("winery_id"), state.get("winery_name"), state.get("nome_adega")
        ])
        mobile_link = state.get("mobile_link") if isinstance(state.get("mobile_link"), dict) else {}
        if isinstance(mobile_link, dict):
            values.extend([
                mobile_link.get("adega_id"), mobile_link.get("winery_id"), mobile_link.get("winery_name")
            ])
    adega_id = ""
    for v in values:
        txt = str(v or "").strip()
        if txt:
            adega_id = txt
            break
    if not adega_id:
        adega_id = "BAKUS"
    return {"adega_id": adega_id}


def load_state() -> Dict[str, Any]:
    if not DATA_PATH.exists():
        return {
            "tanks": [],
            "stage_groups": [],
            "stage_stocks": {},
            "tasks": [],
            "completed": [],
            "wine_registry": {},
            "producers": {},
        }
    try:
        return json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Não foi possível ler {DATA_PATH}: {exc}") from exc



def save_state(state: Dict[str, Any]) -> None:
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")



def to_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        if isinstance(value, str):
            value = value.strip().replace(",", ".")
            if not value:
                return default
        return float(value)
    except Exception:
        return default



def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except Exception:
        return default



def producer_name(state: Dict[str, Any], producer_key: str) -> str:
    producers = state.get("producers", {}) or {}
    payload = producers.get(producer_key, {}) if isinstance(producers, dict) else {}
    if isinstance(payload, dict):
        return str(payload.get("name") or producer_key or "-")
    return producer_key or "-"



def sort_by_position(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(items, key=lambda x: (to_float(x.get("y")), to_float(x.get("x"))))



def stage_stock_label(group: Dict[str, Any], state: Dict[str, Any]) -> str:
    stock_name = str(group.get("stock_name") or "")
    stock = (state.get("stage_stocks") or {}).get(stock_name, {}) if stock_name else {}
    base_name = str(stock.get("name") or stock_name or "Depósito")
    liters = to_float(group.get("liters_per_unit") or stock.get("liters_per_unit"))
    liters_txt = f"{liters:.0f} L" if liters > 0 else "0 L"
    return f"{base_name} · {liters_txt}"



def source_info(task: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, str]:
    sid = to_int(task.get("source_id"))
    tanks = {to_int(t.get("id")): t for t in state.get("tanks", [])}
    stage_groups = {to_int(g.get("group_id")): g for g in state.get("stage_groups", [])}

    if sid > 0:
        t = tanks.get(sid)
        if t:
            return {
                "name": str(t.get("name") or f"#{sid}"),
                "producer_key": str(t.get("producer_key") or ""),
                "producer_name": producer_name(state, str(t.get("producer_key") or "")),
                "ano": str(t.get("ano") or "-"),
                "tipo": str(t.get("tipo") or "-"),
                "wine_name": str(t.get("nome_vinho") or "-"),
            }
    elif sid < 0:
        g = stage_groups.get(abs(sid))
        if g:
            return {
                "name": f"{g.get('nome_vinho') or '-'} ({stage_stock_label(g, state)})",
                "producer_key": str(g.get("producer_key") or ""),
                "producer_name": producer_name(state, str(g.get("producer_key") or "")),
                "ano": str(g.get("ano") or "-"),
                "tipo": str(g.get("tipo") or "-"),
                "wine_name": str(g.get("nome_vinho") or "-"),
            }
    return {
        "name": f"#{sid}",
        "producer_key": "",
        "producer_name": "-",
        "ano": "-",
        "tipo": "-",
        "wine_name": "-",
    }



def target_name(task: Dict[str, Any], state: Dict[str, Any]) -> str:
    tid = task.get("target_id")
    if tid is None:
        return ""
    tid = to_int(tid)
    tanks = {to_int(t.get("id")): t for t in state.get("tanks", [])}
    stage_groups = {to_int(g.get("group_id")): g for g in state.get("stage_groups", [])}
    if tid > 0:
        t = tanks.get(tid)
        return str(t.get("name") or f"#{tid}") if t else f"#{tid}"
    if tid < 0:
        g = stage_groups.get(abs(tid))
        return f"{g.get('nome_vinho') or '-'} ({stage_stock_label(g, state)})" if g else f"#{tid}"
    return ""



def normalize_tank(t: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    wine_id = str(t.get("wine_id") or "")
    wine = ((state.get("wine_registry") or {}).get(wine_id)) if wine_id else {}
    quantity = to_float(t.get("quantity"))
    capacity = to_float(t.get("capacity"))
    producer_key = str(t.get("producer_key") or (wine.get("producer_key") if isinstance(wine, dict) else "") or "")
    return {
        "id": to_int(t.get("id")),
        "x": to_float(t.get("x")),
        "y": to_float(t.get("y")),
        "size": max(90, to_int(t.get("size"), 120)),
        "name": str(t.get("name") or "Cuba"),
        "quantity": quantity,
        "capacity": capacity,
        "fill_ratio": (max(0.0, min(1.0, quantity / capacity)) if capacity > 0 else (1.0 if quantity > 0 else 0.0)),
        "producer_name": producer_name(state, producer_key),
        "wine_name": str((wine.get("nome_vinho") if isinstance(wine, dict) else "") or t.get("nome_vinho") or "-"),
        "tipo": str((wine.get("tipo") if isinstance(wine, dict) else "") or t.get("tipo") or "-"),
        "ano": str((wine.get("ano") if isinstance(wine, dict) else "") or t.get("ano") or "-"),
        "ring_color": str(t.get("ring_color") or "#555555"),
        "note_text": str(t.get("note_text") or ""),
        "wine_id": str(t.get("wine_id") or wine_id or ""),
        "raw_wine_id": str(t.get("wine_id") or wine_id or ""),
    }



def normalize_stage_group(g: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    wine_id = str(g.get("wine_id") or "")
    wine = ((state.get("wine_registry") or {}).get(wine_id)) if wine_id else {}
    units_total = to_int(g.get("units_total"), 0)
    liters_per_unit = to_float(g.get("liters_per_unit"), 0.0)
    producer_key = str(g.get("producer_key") or (wine.get("producer_key") if isinstance(wine, dict) else "") or "")
    return {
        "group_id": to_int(g.get("group_id")),
        "x": to_float(g.get("x")),
        "y": to_float(g.get("y")),
        "stock_name": str(g.get("stock_name") or ""),
        "shape": str(g.get("shape") or g.get("shape_type") or "rectangulo"),
        "color": str(g.get("color") or "#D2A679"),
        "units_total": units_total,
        "liters_per_unit": liters_per_unit,
        "liters_total": units_total * liters_per_unit,
        "producer_name": producer_name(state, producer_key),
        "wine_name": str((wine.get("nome_vinho") if isinstance(wine, dict) else "") or g.get("nome_vinho") or "-"),
        "tipo": str((wine.get("tipo") if isinstance(wine, dict) else "") or g.get("tipo") or "-"),
        "ano": str((wine.get("ano") if isinstance(wine, dict) else "") or g.get("ano") or "-"),
        "label": stage_stock_label(g, state),
        "note_text": str(g.get("note_text") or ""),
        "wine_id": str(g.get("wine_id") or wine_id or ""),
        "raw_wine_id": str(g.get("wine_id") or wine_id or ""),
    }



def normalize_task(idx: int, task: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    src = source_info(task, state)
    qty = to_float(task.get("qty"))
    action = str(task.get("action") or "Ação")
    return {
        "id": idx,
        "action": action,
        "qty": qty,
        "qty_label": f"{qty:.0f} L" if qty > 0 else "—",
        "source_name": src["name"],
        "target_name": target_name(task, state),
        "wine_name": src["wine_name"],
        "ano": src["ano"],
        "tipo": src["tipo"],
        "producer_name": src["producer_name"],
        "details": str(task.get("details") or ""),
        "lot_number": str(task.get("lot_number") or ""),
        "raw": task,
    }



def current_date_str() -> str:
    return datetime.now().strftime("%d-%m-%Y")



def parse_units_from_details(details: str) -> int:
    if not details:
        return 0
    m = re.search(r"Unidades:\s*(\d+)", details)
    return int(m.group(1)) if m else 0



def find_tank(state: Dict[str, Any], tank_id: int) -> Optional[Dict[str, Any]]:
    for t in state.get("tanks", []):
        if to_int(t.get("id")) == tank_id:
            return t
    return None



def find_stage_group(state: Dict[str, Any], group_id: int) -> Optional[Dict[str, Any]]:
    for g in state.get("stage_groups", []):
        if to_int(g.get("group_id")) == group_id:
            return g
    return None



def liters_in_stage_group(group: Dict[str, Any]) -> float:
    return to_int(group.get("units_total")) * to_float(group.get("liters_per_unit"))





def copy_wine_fields(src: Dict[str, Any], dst: Dict[str, Any]) -> None:
    for key, default in (
        ("producer_key", ""),
        ("nome_vinho", ""),
        ("tipo", ""),
        ("castas", ""),
        ("ano", ""),
        ("alcool", ""),
        ("wine_id", ""),
        ("note_text", ""),
        ("stage_goal_months", 0),
        ("last_topup_date", ""),
    ):
        dst[key] = src.get(key, default)
    dst["ring_color"] = str(src.get("ring_color") or "#555555")


def clear_wine_fields(item: Dict[str, Any]) -> None:
    item["producer_key"] = ""
    item["nome_vinho"] = ""
    item["tipo"] = ""
    item["castas"] = ""
    item["ano"] = ""
    item["alcool"] = ""
    item["wine_id"] = ""
    item["note_text"] = ""
    item["stage_goal_months"] = 0
    item["last_topup_date"] = ""
    item["ring_color"] = "#555555"


def stage_stock_record(state: Dict[str, Any], stock_name: str) -> Optional[Dict[str, Any]]:
    if not stock_name:
        return None
    payload = (state.get("stage_stocks") or {}).get(stock_name)
    return payload if isinstance(payload, dict) else None

def apply_task_to_state(state: Dict[str, Any], task_index: int) -> Dict[str, Any]:
    tasks = state.get("tasks", []) or []
    if not (0 <= task_index < len(tasks)):
        raise HTTPException(status_code=404, detail="Ação não encontrada")

    task = tasks.pop(task_index)
    action = str(task.get("action") or "").strip()
    sid = to_int(task.get("source_id"))
    tid_raw = task.get("target_id")
    tid = None if tid_raw is None else to_int(tid_raw)
    qty = max(0.0, to_float(task.get("qty")))
    details = str(task.get("details") or "")

    src = find_tank(state, sid) if sid > 0 else (find_stage_group(state, abs(sid)) if sid < 0 else None)
    dst = find_tank(state, tid) if (tid or 0) > 0 else (find_stage_group(state, abs(tid)) if (tid or 0) < 0 else None)

    src_name = f"#{sid}"
    dst_name = ""
    producer_key = ""
    ano = "-"
    tipo = "-"
    wine_name = "-"

    if sid > 0 and isinstance(src, dict):
        src_name = str(src.get("name") or f"#{sid}")
        producer_key = str(src.get("producer_key") or "")
        ano = str(src.get("ano") or "-")
        tipo = str(src.get("tipo") or "-")
        wine_name = str(src.get("nome_vinho") or "-")
    elif sid < 0 and isinstance(src, dict):
        src_name = f"{src.get('nome_vinho') or '-'} ({stage_stock_label(src, state)})"
        producer_key = str(src.get("producer_key") or "")
        ano = str(src.get("ano") or "-")
        tipo = str(src.get("tipo") or "-")
        wine_name = str(src.get("nome_vinho") or "-")

    if action in {"Tirar uma amostra", "Tirar análises", "Lavagem", "Remontagem", "Outros"}:
        pass

    elif action == "Engarrafar" and isinstance(src, dict) and sid > 0:
        litros = qty if qty > 0 else to_float(src.get("quantity"))
        src["quantity"] = 0.0
        clear_wine_fields(src)
        lot_label = str(task.get("lot_number") or "").strip()
        final_details = details
        if lot_label:
            final_details = f"Lote: {lot_label}" + (f"\n{details}" if details else "")
        task["details"] = final_details
        dst_name = "Engarrafado"
        if litros > 0:
            state.setdefault("bottled_lots", []).append({
                "date": current_date_str(),
                "lot_number": lot_label or "-",
                "producer": producer_name(state, producer_key),
                "ano": ano,
                "tipo": tipo,
                "castas": str(src.get("castas") or ""),
                "quantity_total": litros,
                "wine_id": str(src.get("wine_id") or ""),
                "wine_name": wine_name,
            })
        qty = litros

    elif action == "Passagem para Estágio" and sid > 0 and isinstance(src, dict):
        litros = qty
        if litros > 0:
            src["quantity"] = max(0.0, to_float(src.get("quantity")) - litros)
        units = parse_units_from_details(details)
        stock_key_match = re.search(r"StockKey:\s*([^|\n]+)", details)
        stock_name = stock_key_match.group(1).strip() if stock_key_match else ""
        if stock_name:
            stage_group = None
            src_wine_id = str(src.get("wine_id") or "")
            for g in state.get("stage_groups", []):
                if str(g.get("stock_name") or "") == stock_name and str(g.get("wine_id") or "") == src_wine_id:
                    stage_group = g
                    break
            if stage_group is None:
                stock = stage_stock_record(state, stock_name) or {}
                next_gid = max([to_int(g.get("group_id"), 0) for g in state.get("stage_groups", [])] + [0]) + 1
                new_group = {
                    "group_id": next_gid,
                    "x": 20 + (len(state.get("stage_groups", [])) % 3) * 130,
                    "y": 20 + (len(state.get("stage_groups", [])) // 3) * 130,
                    "stock_name": stock_name,
                    "shape": str(stock.get("shape") or "rectangulo"),
                    "color": str(stock.get("color") or "#D2A679"),
                    "units_total": max(0, units),
                    "liters_per_unit": to_float(stock.get("liters_per_unit"), 0.0),
                }
                copy_wine_fields(src, new_group)
                state.setdefault("stage_groups", []).append(new_group)
                stage_group = new_group
            else:
                stage_group["units_total"] = to_int(stage_group.get("units_total")) + max(0, units)
            dst_name = f"{stage_group.get('nome_vinho') or '-'} ({stage_stock_label(stage_group, state)})"
            stock_payload = stage_stock_record(state, stock_name)
            if stock_payload is not None and units > 0:
                stock_payload["qty_available"] = max(0, to_int(stock_payload.get("qty_available")) - units)
        if to_float(src.get("quantity")) <= 0.0001:
            src["quantity"] = 0.0
            clear_wine_fields(src)

    elif sid < 0 and "Estágio → Cuba" in action and isinstance(src, dict) and isinstance(dst, dict) and tid and tid > 0:
        litros = qty
        if to_float(dst.get("quantity")) <= 0.0001:
            copy_wine_fields(src, dst)
        dst["quantity"] = to_float(dst.get("quantity")) + litros
        units = parse_units_from_details(details)
        if units <= 0:
            liters_per_unit = to_float(src.get("liters_per_unit"))
            if liters_per_unit > 0:
                units = round(litros / liters_per_unit)
        if units > 0:
            src["units_total"] = max(0, to_int(src.get("units_total")) - units)
            stock_payload = stage_stock_record(state, str(src.get("stock_name") or ""))
            if stock_payload is not None:
                stock_payload["qty_available"] = to_int(stock_payload.get("qty_available")) + units
        dst_name = str(dst.get("name") or f"#{tid}")

    elif tid is not None and tid < 0 and "Cuba → Estágio" in action and isinstance(src, dict) and isinstance(dst, dict):
        litros = qty
        if litros > 0:
            src["quantity"] = max(0.0, to_float(src.get("quantity")) - litros)
        dst["last_topup_date"] = current_date_str()
        dst_name = f"{dst.get('nome_vinho') or '-'} ({stage_stock_label(dst, state)})"
        if to_float(src.get("quantity")) <= 0.0001:
            src["quantity"] = 0.0
            clear_wine_fields(src)

    elif action in ["Passagem a limpo", "Passagem de tudo", "Filtração", "Filtração + lote", "Lote"] and isinstance(src, dict) and isinstance(dst, dict) and sid > 0 and tid and tid > 0:
        litros = to_float(src.get("quantity")) if action == "Passagem de tudo" else qty
        if litros <= 0.0:
            litros = to_float(src.get("quantity"))
        if to_float(dst.get("quantity")) <= 0.0001:
            copy_wine_fields(src, dst)
        src["quantity"] = max(0.0, to_float(src.get("quantity")) - litros)
        dst["quantity"] = to_float(dst.get("quantity")) + litros
        dst_name = str(dst.get("name") or f"#{tid}")
        if to_float(src.get("quantity")) <= 0.0001:
            src["quantity"] = 0.0
            clear_wine_fields(src)

    else:
        if sid > 0 and isinstance(src, dict) and qty > 0:
            src["quantity"] = max(0.0, to_float(src.get("quantity")) - qty)
            if to_float(src.get("quantity")) <= 0.0001:
                src["quantity"] = 0.0
                clear_wine_fields(src)
        elif sid < 0 and isinstance(src, dict) and qty > 0:
            liters_per_unit = to_float(src.get("liters_per_unit"))
            if liters_per_unit > 0:
                src_liters = liters_in_stage_group(src)
                new_liters = max(0.0, src_liters - qty)
                src["units_total"] = max(0, round(new_liters / liters_per_unit))
        if tid is not None:
            if tid > 0 and isinstance(dst, dict) and qty > 0:
                if to_float(dst.get("quantity")) <= 0.0001 and isinstance(src, dict):
                    copy_wine_fields(src, dst)
                dst["quantity"] = max(0.0, to_float(dst.get("quantity")) + qty)
                dst_name = str(dst.get("name") or f"#{tid}")
            elif tid < 0 and isinstance(dst, dict) and qty > 0:
                liters_per_unit = to_float(dst.get("liters_per_unit"))
                if liters_per_unit > 0:
                    dst_liters = liters_in_stage_group(dst)
                    new_liters = dst_liters + qty
                    dst["units_total"] = max(0, round(new_liters / liters_per_unit))
                dst_name = f"{dst.get('nome_vinho') or '-'} ({stage_stock_label(dst, state)})"

    state["stage_groups"] = [g for g in state.get("stage_groups", []) if to_int(g.get("units_total"), 0) > 0]

    completed = state.setdefault("completed", [])
    completed.append(
        {
            "date": current_date_str(),
            "producer_key": producer_key,
            "producer_name": producer_name(state, producer_key),
            "action": action or "Ação",
            "source_name": src_name,
            "target_name": dst_name,
            "qty": qty,
            "details": str(task.get("details") or ""),
            "wine_name": wine_name,
            "ano": ano,
            "tipo": tipo,
        }
    )

    src_wine_id_before_clear = str(src.get("wine_id") or "").strip() if isinstance(src, dict) else ""
    dst_wine_id_before_clear = str(dst.get("wine_id") or "").strip() if isinstance(dst, dict) else ""
    history_wine_id = src_wine_id_before_clear or dst_wine_id_before_clear
    if history_wine_id:
        state.setdefault("wine_history", {}).setdefault(history_wine_id, []).append(
            {
                "date": current_date_str(),
                "action": action or "Ação",
                "source": src_name,
                "target": dst_name or "-",
                "qty": float(qty or 0.0),
                "details": str(task.get("details") or ""),
            }
        )

    save_state(state)
    return state




def build_snapshot(profile: Optional[str] = None) -> Dict[str, Any]:
    state = load_state()
    tanks = [normalize_tank(t, state) for t in state.get("tanks", [])]
    stage = [normalize_stage_group(g, state) for g in state.get("stage_groups", [])]
    tasks = [normalize_task(i, t, state) for i, t in enumerate(state.get("tasks", []))]
    wine_history = state.get("wine_history") or {}
    wine_analyses = state.get("wine_analyses") or {}
    role = str(profile or "").strip().lower()
    allow_analyses = role == "consulta"
    wine_map: Dict[str, Dict[str, Any]] = {}
    for tank in tanks:
        wid = str(tank.get("wine_id") or "").strip()
        if wid:
            wine_map[wid] = {
                "wine_id": wid,
                "name": tank.get("wine_name") or "-",
                "tipo": tank.get("tipo") or "-",
                "ano": tank.get("ano") or "-",
                "producer_name": tank.get("producer_name") or "-",
                "history": list(wine_history.get(wid) or []),
                "analyses": (list(wine_analyses.get(wid) or []) if allow_analyses else []),
            }
    for grp in stage:
        wid = str(grp.get("wine_id") or "").strip()
        if wid and wid not in wine_map:
            wine_map[wid] = {
                "wine_id": wid,
                "name": grp.get("wine_name") or "-",
                "tipo": grp.get("tipo") or "-",
                "ano": grp.get("ano") or "-",
                "producer_name": grp.get("producer_name") or "-",
                "history": list(wine_history.get(wid) or []),
                "analyses": (list(wine_analyses.get(wid) or []) if allow_analyses else []),
            }
    identity = get_adega_identity(state)
    return {
        "data_path": str(DATA_PATH),
        "adega_id": identity["adega_id"],
        "access_code_required": bool(get_access_entries() or get_access_code()),
        "access_profiles": [{"role": e.get("role"), "label": e.get("label")} for e in get_access_entries()],
        "adega": sort_by_position(tanks),
        "estagio": sort_by_position(stage),
        "tasks": tasks,
        "wines": sorted(wine_map.values(), key=lambda x: (str(x.get("name") or "").lower(), str(x.get("ano") or ""))),
        "stats": {
            "tanks": len(tanks),
            "stage_groups": len(stage),
            "tasks": len(tasks),
            "completed": len(state.get("completed", []) or []),
        },
    }


# ---------------- app ----------------

app = FastAPI(title=APP_TITLE)
_ws_clients: set[WebSocket] = set()
_last_state_fingerprint = ""


def state_fingerprint() -> str:
    parts = []
    for path in (DATA_PATH, get_mobile_config_path()):
        try:
            st = path.stat()
            parts.append(f"{path}:{st.st_mtime_ns}:{st.st_size}")
        except Exception:
            parts.append(f"{path}:missing")
    return "|".join(parts)


async def broadcast_snapshot() -> None:
    global _last_state_fingerprint
    dead: list[WebSocket] = []
    for ws in list(_ws_clients):
        try:
            profile = str(ws.query_params.get("profile") or "").strip().lower()
            await ws.send_json({"type": "snapshot", "snapshot": build_snapshot(profile=profile)})
        except Exception:
            dead.append(ws)
    for ws in dead:
        _ws_clients.discard(ws)
    _last_state_fingerprint = state_fingerprint()


@app.on_event("startup")
async def startup_events() -> None:
    global _last_state_fingerprint
    _last_state_fingerprint = state_fingerprint()
    async def watcher():
        global _last_state_fingerprint
        while True:
            await asyncio.sleep(0.8)
            current = state_fingerprint()
            if current != _last_state_fingerprint:
                await broadcast_snapshot()
    asyncio.create_task(watcher())


class CompletePayload(BaseModel):
    task_id: int
    requested_profile: Optional[str] = None


class AccessPayload(BaseModel):
    code: str
    requested_profile: Optional[str] = None


@app.post("/api/access/validate")
def api_access_validate(payload: AccessPayload) -> JSONResponse:
    requested = str(payload.requested_profile or "").strip().lower() or None
    entries = get_access_entries()
    if entries:
        typed = str(payload.code or "").strip()
        for entry in entries:
            if typed != str(entry.get("code") or "").strip():
                continue
            role = str(entry.get("role") or "worker").strip() or "worker"
            label = str(entry.get("label") or ("Consultor" if role == "consulta" else "Adegueiro")).strip()
            if requested and requested != role:
                expected_label = "Consultor" if requested == "consulta" else "Adegueiro"
                raise HTTPException(status_code=401, detail=f"Este código não pertence ao perfil {expected_label}")
            return JSONResponse({"ok": True, "required": True, "role": role, "label": label})
        raise HTTPException(status_code=401, detail="Código inválido")
    expected = get_access_code()
    if not expected:
        return JSONResponse({"ok": True, "required": False})
    if str(payload.code or "").strip() != expected:
        raise HTTPException(status_code=401, detail="Código inválido")
    role = requested or "worker"
    label = "Consultor" if role == "consulta" else "Adegueiro"
    return JSONResponse({"ok": True, "required": True, "role": role, "label": label})


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> str:
    profile = str(request.query_params.get("profile") or "worker").strip().lower()
    if profile not in {"worker", "consulta"}:
        profile = "worker"
    return HTML_PAGE.replace("__PROFILE_HINT__", profile)


@app.get("/worker", response_class=HTMLResponse)
def home_worker() -> str:
    return HTML_PAGE.replace("__PROFILE_HINT__", "worker")


@app.get("/consulta", response_class=HTMLResponse)
def home_consulta() -> str:
    return HTML_PAGE.replace("__PROFILE_HINT__", "consulta")


@app.get("/api/state")
def api_state(request: Request) -> JSONResponse:
    profile = str(request.query_params.get("profile") or "").strip().lower()
    return JSONResponse(build_snapshot(profile=profile))


@app.post("/api/tasks/complete")
async def api_complete_task(payload: CompletePayload) -> JSONResponse:
    requested = str(payload.requested_profile or "").strip().lower()
    if requested == "consulta":
        raise HTTPException(status_code=403, detail="O perfil Consultor não pode concluir ações")
    state = load_state()
    apply_task_to_state(state, payload.task_id)
    await broadcast_snapshot()
    return JSONResponse({"ok": True, "snapshot": build_snapshot(profile=requested or "worker")})


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    profile = str(websocket.query_params.get("profile") or "").strip().lower()
    await websocket.accept()
    _ws_clients.add(websocket)
    try:
        await websocket.send_json({"type": "snapshot", "snapshot": build_snapshot(profile=profile)})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        _ws_clients.discard(websocket)
    except Exception:
        _ws_clients.discard(websocket)


@app.get("/manifest.webmanifest")
def manifest(request: Request) -> Response:
    identity = get_adega_identity()
    profile = str(request.query_params.get("profile") or "worker").strip().lower()
    if profile not in {"worker", "consulta"}:
        profile = "worker"
    label = "Consultor" if profile == "consulta" else "Adegueiro"
    manifest_data = {
        "id": f"/manifest.webmanifest?profile={profile}",
        "name": f"BAKUS Mobile - {identity['adega_id']} - {label}",
        "short_name": f"BAKUS {label}",
        "start_url": f"/?profile={profile}",
        "scope": "/",
        "display": "standalone",
        "background_color": "#f7f8f6",
        "theme_color": "#1b263b",
        "description": "Ligação móvel ao BAKUS",
        "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
    }
    return Response(content=json.dumps(manifest_data, ensure_ascii=False), media_type="application/manifest+json")


@app.get("/icon.svg")
def icon_svg() -> Response:
    svg = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 256 256'><rect width='256' height='256' rx='56' fill='#1b263b'/><circle cx='128' cy='120' r='66' fill='none' stroke='#d2a679' stroke-width='18'/><path d='M62 132h132' stroke='#d2a679' stroke-width='18' stroke-linecap='round'/><path d='M128 52c24 18 42 41 42 72 0 33-19 59-42 80-23-21-42-47-42-80 0-31 18-54 42-72z' fill='#2f80ed' opacity='.28'/><text x='128' y='222' text-anchor='middle' fill='#ffffff' font-family='Arial, sans-serif' font-size='28' font-weight='700'>WF</text></svg>"""
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/sw.js")
def service_worker() -> Response:
    js = """
const CACHE_NAME = 'bakus-mobile-v7';
self.addEventListener('install', event => { self.skipWaiting(); });
self.addEventListener('activate', event => { event.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  if (req.url.includes('/api/') || req.url.includes('/ws')) return;
  event.respondWith(fetch(req).catch(() => caches.match(req)));
});
"""
    return Response(content=js, media_type="application/javascript")

HTML_PAGE = r'''<!doctype html>
<html lang="pt-PT"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><meta name="theme-color" content="#1b263b"><link rel="manifest" href="/manifest.webmanifest?profile=__PROFILE_HINT__"><title>BAKUS Mobile</title><style>:root{--bg:#f7f8f6;--card:#fff;--line:#d9d4c9;--text:#1b263b;--muted:#6b7280;--blue:#2f80ed}*{box-sizing:border-box}body{margin:0;font-family:Segoe UI,Arial,sans-serif;background:var(--bg);color:var(--text)}.wrap{padding:14px;max-width:980px;margin:0 auto}.topbar{position:sticky;top:0;background:var(--bg);padding-bottom:10px;z-index:5}.title{font-size:24px;font-weight:700}.tabs{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}.tab,.btn{border:none;border-radius:12px;padding:10px 14px;font-weight:600}.tab{background:#e8ecef;color:var(--text)}.tab.active,.btn{background:#1b263b;color:#fff}.btn.secondary{background:#e8ecef;color:var(--text)}.btn.ghost{background:#fff;color:var(--text);border:1px solid var(--line)}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.stat,.tank,.stage,.task,.wine-card,.modal-card,.access-card{background:var(--card);border:1px solid var(--line);border-radius:16px}.stat{padding:12px;text-align:center}.stat .n{font-size:24px;font-weight:700}.stat .l{font-size:12px;color:var(--muted)}.page{display:none}.page.active{display:block}.layout-grid,.task-list,.wine-list{display:grid;gap:12px}.layout-grid{grid-template-columns:repeat(auto-fit,minmax(170px,1fr));margin-top:12px}.task-list,.wine-list{margin-top:12px}.tank,.stage,.task,.wine-card{padding:14px}.ring{width:72px;height:72px;border-radius:999px;border:8px solid var(--line);position:relative;overflow:hidden;margin-bottom:10px}.ring::after{content:'';position:absolute;inset:8px;background:#fff;border-radius:999px}.fill{position:absolute;left:0;right:0;bottom:0;background:var(--blue);z-index:0}.name{font-weight:700;margin-bottom:6px}.meta,.muted{color:var(--muted);font-size:13px}.qty{margin-top:8px;font-weight:600}.task-top{font-weight:700;margin-bottom:8px}.task-details{margin-top:8px;color:#374151;font-size:13px;white-space:pre-wrap}.access-shell,.modal-shell{position:fixed;inset:0;background:rgba(15,23,42,.55);display:none;align-items:center;justify-content:center;padding:18px;z-index:50}.access-shell.active,.modal-shell.active{display:flex}.access-card,.modal-card{width:min(680px,100%);padding:18px}.access-title{font-size:22px;font-weight:700;margin-bottom:8px}.input{width:100%;padding:12px 14px;border-radius:12px;border:1px solid var(--line);margin:12px 0}.error{color:#b91c1c;min-height:20px;font-size:13px}.footer{margin:18px 0 8px;color:var(--muted);font-size:12px;text-align:center}.empty{padding:24px;text-align:center;color:var(--muted)}.wine-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}.wine-entry{padding:10px 0;border-top:1px solid #ece8df}.wine-entry:first-child{border-top:none}.wine-entry-title{font-weight:700;margin-bottom:4px}@media(max-width:700px){.stats{grid-template-columns:repeat(2,1fr)}}</style></head><body><div class="access-shell" id="access-shell"><div class="access-card"><div class="access-title">Entrar no BAKUS Mobile</div><div class="muted" id="access-subtitle">Introduz o código de acesso da adega.</div><input class="input" id="access-code" type="password" placeholder="Código de acesso"><div class="error" id="access-error"></div><button class="btn" id="access-submit">Entrar</button></div></div><div class="modal-shell" id="wine-modal"><div class="modal-card"><div style="display:flex;justify-content:space-between;gap:12px;align-items:center"><div><div class="access-title" id="wine-modal-title">Vinho</div><div class="muted" id="wine-modal-sub"></div></div><button class="btn ghost" id="wine-close">Fechar</button></div><div class="wine-actions"><button class="btn secondary" id="show-analises">Análises</button><button class="btn secondary" id="show-historico">Histórico</button></div><div id="wine-analyses"></div><div id="wine-history" style="display:none"></div></div></div><div class="wrap" id="app-wrap"><div class="topbar"><div style="display:flex;gap:10px;align-items:center;justify-content:space-between;"><div class="title">BAKUS Mobile</div><button class="btn" onclick="fetchState()">Atualizar</button></div><div class="tabs"><button class="tab active" data-page="adega">Adega</button><button class="tab" data-page="estagio">Estágio</button><button class="tab" data-page="acoes">Ações</button><button class="tab" data-page="vinhos">Vinhos</button></div><div class="stats" id="stats"></div></div><section class="page active" id="page-adega"><div class="layout-grid" id="adega-grid"></div></section><section class="page" id="page-estagio"><div class="layout-grid" id="estagio-grid"></div></section><section class="page" id="page-acoes"><div class="task-list" id="task-list"></div></section><section class="page" id="page-vinhos"><div class="wine-list" id="wine-list"></div></section><div class="footer" id="footer"></div></div><script>const state={snapshot:null,isUnlocked:false,accessCodeRequired:false,profileHint:'__PROFILE_HINT__',role:'worker',roleLabel:'Adegueiro',socket:null};function readProfileHint(){try{const p=new URLSearchParams(window.location.search||'');const raw=String(p.get('profile')||state.profileHint||'worker').trim().toLowerCase();state.profileHint=(raw==='consulta'||raw==='worker')?raw:'worker'}catch(_){state.profileHint='worker'}}function euroish(n){return Number(n||0).toFixed(0)+' L'}function htmlEscape(v){return String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')}function setUnlocked(ok){state.isUnlocked=!!ok;document.getElementById('access-shell').classList.toggle('active',state.accessCodeRequired&&!state.isUnlocked)}function ensureAccessGate(forceShow=false){const subtitle=document.getElementById('access-subtitle');const error=document.getElementById('access-error');if(!state.accessCodeRequired){state.isUnlocked=true;state.role=state.profileHint||'worker';state.roleLabel=state.role==='consulta'?'Consultor':'Adegueiro';setUnlocked(true);return}if(state.isUnlocked&&!forceShow){setUnlocked(true);return}const expectedLabel=state.profileHint==='consulta'?'Consultor':'Adegueiro';subtitle.textContent=`Adega: ${state.snapshot?.adega_id||'BAKUS'} · Perfil: ${expectedLabel} · Introduz o código de acesso.`;state.isUnlocked=false;state.role=state.profileHint||'worker';state.roleLabel=expectedLabel;error.textContent=forceShow?`Introduz o código do perfil ${expectedLabel}.`:'';setUnlocked(false)}async function validateAccessCode(){const input=document.getElementById('access-code');const error=document.getElementById('access-error');const code=String(input.value||'').trim();if(!code){error.textContent='Introduz o código de acesso.';input.focus();return}try{const res=await fetch('/api/access/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code,requested_profile:state.profileHint})});const data=await res.json();if(!res.ok||!data.ok)throw new Error(data.detail||'Código inválido');state.role=data.role||state.profileHint||'worker';state.roleLabel=data.label||(state.role==='consulta'?'Consultor':'Adegueiro');input.value='';error.textContent='';setUnlocked(true);render()}catch(err){error.textContent=err.message||'Código inválido'}}async function fetchState(){const res=await fetch('/api/state?profile='+encodeURIComponent(state.role||state.profileHint||'worker'),{cache:'no-store'});if(!res.ok)throw new Error('Falha ao ler estado');state.snapshot=await res.json();state.accessCodeRequired=!!state.snapshot.access_code_required;render();ensureAccessGate()}function renderStats(){const s=state.snapshot.stats||{};document.getElementById('stats').innerHTML=[['Cubas',s.tanks||0],['Estágio',s.stage_groups||0],['Pendentes',s.tasks||0],['Concluídas',s.completed||0]].map(([l,n])=>`<div class="stat"><div class="n">${n}</div><div class="l">${l}</div></div>`).join('')}function renderAdega(){const root=document.getElementById('adega-grid');const items=state.snapshot.adega||[];if(!items.length){root.innerHTML='<div class="empty">Sem cubas no layout.</div>';return}root.innerHTML=items.map(t=>`<div class="tank" onclick="openWine('${String(t.wine_id||'').replaceAll("'",'&#39;')}')"><div class="ring" style="border-color:${htmlEscape(t.ring_color||'#555555')}"><div class="fill" style="height:${Math.max(0,Math.min(100,(t.fill_ratio||0)*100))}%"></div></div><div class="name">${htmlEscape(t.name)}</div><div class="meta">${htmlEscape(t.wine_name)}<br>${htmlEscape(t.tipo)} · ${htmlEscape(t.ano)}<br>${htmlEscape(t.producer_name)}</div><div class="qty">${euroish(t.quantity)} / ${euroish(t.capacity)}</div></div>`).join('')}function renderEstagio(){const root=document.getElementById('estagio-grid');const items=state.snapshot.estagio||[];if(!items.length){root.innerHTML='<div class="empty">Sem grupos no estágio.</div>';return}root.innerHTML=items.map(g=>`<div class="stage" onclick="openWine('${String(g.wine_id||'').replaceAll("'",'&#39;')}')"><div class="name">${htmlEscape(g.wine_name)}</div><div class="meta">${htmlEscape(g.label)}<br>${htmlEscape(g.tipo)} · ${htmlEscape(g.ano)}<br>${htmlEscape(g.producer_name)}</div><div class="qty">${euroish(g.liters_total)}</div></div>`).join('')}function renderTasks(){const root=document.getElementById('task-list');const items=state.snapshot.tasks||[];if(!items.length){root.innerHTML='<div class="empty">Sem ações pendentes.</div>';return}root.innerHTML=items.map(t=>`<div class="task"><div class="task-top">${htmlEscape(t.source_name)} <small>→ ${htmlEscape(t.action)}${t.target_name?' → '+htmlEscape(t.target_name):''}</small></div><div class="meta">Vinho: ${htmlEscape(t.wine_name)} · Ano: ${htmlEscape(t.ano)} · Tipo: ${htmlEscape(t.tipo)} · Produtor: ${htmlEscape(t.producer_name)} · Qtd: ${htmlEscape(t.qty_label)}</div>${t.details?`<div class="task-details">${htmlEscape(t.details)}</div>`:''}${state.role==='consulta'?`<div class="muted" style="margin-top:10px">Perfil de consulta: sem permissão para concluir ações.</div>`:`<button class="btn" style="margin-top:10px" onclick="completeTask(${t.id}, this)">Concluir</button>`}</div>`).join('')}function renderWines(){const root=document.getElementById('wine-list');const items=state.snapshot.wines||[];if(!items.length){root.innerHTML='<div class="empty">Sem vinhos disponíveis.</div>';return}root.innerHTML=items.map(w=>`<div class="wine-card" onclick="openWine('${String(w.wine_id||'').replaceAll("'",'&#39;')}')"><div class="name">${htmlEscape(w.name||'-')}</div><div class="meta">${htmlEscape(w.tipo||'-')} · ${htmlEscape(w.ano||'-')}<br>${htmlEscape(w.producer_name||'-')}</div></div>`).join('')}async function completeTask(taskId,btn){if(state.accessCodeRequired&&!state.isUnlocked){ensureAccessGate(true);return}if(state.role==='consulta'){alert('O perfil Consultor não pode concluir ações.');return}if(!confirm('Concluir esta ação?'))return;btn.disabled=true;btn.textContent='A concluir...';try{const res=await fetch('/api/tasks/complete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task_id:taskId,requested_profile:state.role||state.profileHint})});const data=await res.json();if(!res.ok||!data.ok)throw new Error(data.detail||'Falha ao concluir');state.snapshot=data.snapshot;render()}catch(err){alert(err.message||'Erro ao concluir ação');btn.disabled=false;btn.textContent='Concluir'}}function renderFooter(){const adega=state.snapshot?.adega_id||'BAKUS';const roleLabel=state.roleLabel||(state.role==='consulta'?'Consultor':'Adegueiro');const realtime=state.socket&&state.socket.readyState===1?'WebSocket':'Atualização automática';document.getElementById('footer').textContent=`${adega} · ${roleLabel} · ${realtime}`}function formatAnalysisEntry(entry){const rows=[];[['alcohol','Álcool'],['ph','pH'],['total_acidity','Acidez total'],['volatile_acidity','Acidez volátil'],['residual_sugar','Açúcar residual'],['so2_free','SO2 livre'],['so2_total','SO2 total'],['malic_acid','Ácido málico'],['lactic_acid','Ácido láctico'],['density','Densidade']].forEach(([k,label])=>{if(entry&&entry[k])rows.push(`<div>${label}: ${htmlEscape(entry[k])}</div>`)});if(entry&&entry.notes)rows.push(`<div style="margin-top:6px">${htmlEscape(entry.notes)}</div>`);return rows.join('')}function openWine(wid){const wine=(state.snapshot.wines||[]).find(w=>String(w.wine_id||'')===String(wid||''));if(!wine)return;const canSeeAnalyses=state.role==='consulta';document.getElementById('wine-modal-title').textContent=wine.name||'Vinho';document.getElementById('wine-modal-sub').textContent=`${wine.tipo||'-'} · ${wine.ano||'-'} · ${wine.producer_name||'-'}`;document.getElementById('show-analises').style.display=canSeeAnalyses?'inline-block':'none';const analyses=canSeeAnalyses&&Array.isArray(wine.analyses)?wine.analyses.slice().reverse():[];document.getElementById('wine-analyses').innerHTML=analyses.length?analyses.map(e=>`<div class="wine-entry"><div class="wine-entry-title">${htmlEscape(e.date||'Sem data')}</div>${formatAnalysisEntry(e)}</div>`).join(''):'<div class="empty">Sem análises.</div>';const history=Array.isArray(wine.history)?wine.history.slice().reverse():[];document.getElementById('wine-history').innerHTML=history.length?history.map(e=>`<div class="wine-entry"><div class="wine-entry-title">${htmlEscape(e.date||'Sem data')} · ${htmlEscape(e.action||'-')}</div><div>${htmlEscape(e.source||'-')} → ${htmlEscape(e.target||'-')}</div><div>${e.qty?htmlEscape(Number(e.qty).toFixed(0)+' L'):''}</div>${e.details?`<div style="margin-top:6px">${htmlEscape(e.details)}</div>`:''}</div>`).join(''):'<div class="empty">Sem histórico.</div>';showWineSection(canSeeAnalyses?'analises':'historico');document.getElementById('wine-modal').classList.add('active')}function showWineSection(section){if(section==='analises'&&state.role!=='consulta')section='historico';document.getElementById('wine-analyses').style.display=section==='analises'?'block':'none';document.getElementById('wine-history').style.display=section==='historico'?'block':'none'}function connectWebSocket(){try{if(state.socket){try{state.socket.close()}catch(_){}}const proto=window.location.protocol==='https:'?'wss':'ws';const ws=new WebSocket(`${proto}://${window.location.host}/ws?profile=${encodeURIComponent(state.role||state.profileHint||'worker')}`);state.socket=ws;ws.onmessage=ev=>{try{const data=JSON.parse(ev.data||'{}');if(data.type==='snapshot'&&data.snapshot){state.snapshot=data.snapshot;state.accessCodeRequired=!!state.snapshot.access_code_required;render();ensureAccessGate()}}catch(_){}};ws.onopen=()=>renderFooter();ws.onclose=()=>{renderFooter();setTimeout(connectWebSocket,1200)}}catch(_){setTimeout(connectWebSocket,2000)}}function render(){if(!state.snapshot)return;renderStats();renderAdega();renderEstagio();renderTasks();renderWines();renderFooter()}document.querySelectorAll('.tab').forEach(btn=>btn.addEventListener('click',()=>{document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));document.querySelectorAll('.page').forEach(x=>x.classList.remove('active'));btn.classList.add('active');document.getElementById('page-'+btn.dataset.page).classList.add('active')}));document.getElementById('access-submit').addEventListener('click',validateAccessCode);document.getElementById('access-code').addEventListener('keydown',ev=>{if(ev.key==='Enter')validateAccessCode()});document.getElementById('wine-close').addEventListener('click',()=>document.getElementById('wine-modal').classList.remove('active'));document.getElementById('show-analises').addEventListener('click',()=>showWineSection('analises'));document.getElementById('show-historico').addEventListener('click',()=>showWineSection('historico'));readProfileHint();fetchState().then(connectWebSocket).catch(err=>{document.body.innerHTML=`<div style="padding:24px;font-family:Segoe UI,Arial,sans-serif">Erro ao abrir: ${htmlEscape(err.message||err)}</div>`});setInterval(()=>{if(!(state.socket&&state.socket.readyState===1)){fetchState().catch(()=>{})}},8000);</script></body></html>
'''

if __name__ == "__main__":
    import uvicorn

    print(f"A usar data.json em: {DATA_PATH}")
    uvicorn.run(app, host=DEFAULT_HOST, port=DEFAULT_PORT)


@app.post("/set_code")
def set_code(code: str):
    path = get_mobile_config_path()
    data = load_mobile_config()
    data["access_code"] = code
    path.write_text(json.dumps(data), encoding="utf-8")
    return {"ok": True}
