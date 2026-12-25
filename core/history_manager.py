"""用户历史反馈记录模块

云端优先：从 st.secrets 读取 SUPABASE_URL / SUPABASE_KEY / SUPABASE_TABLE（默认 user_history），
用 supabase 表 (user_id, food_id, weight) 持久化；未配置时回退到项目根目录的 history.json。

对外接口：
    load_history(user_id) -> dict[food_id, weight]
    record_action(food_id, action, user_id) -> int
    clear_history(user_id) -> None

读写失败统一抛 HistoryError，由页面负责提示，避免静默失败。
"""
import json
from pathlib import Path

import streamlit as st

# 本地历史文件位置：项目根目录（core/ 的上一级）
_HISTORY_PATH = Path(__file__).resolve().parent.parent / "history.json"

_DEFAULT_TABLE = "user_history"

# 不同动作加的权重分
_ACTION_WEIGHT = {
    "view": 1,       # 点击"看看详情"
    "confirm": 5,    # 点击"就这个了"
}


class HistoryError(RuntimeError):
    """历史偏好读写失败（云端或本地）。"""


# ---------- 配置 ----------
def _get_secret(key):
    """安全读取 st.secrets；没有 secrets 文件时返回 None。"""
    try:
        return st.secrets[key]
    except Exception:
        return None


def _get_config():
    """返回 (url, key, table)；未配置 Supabase 时返回 None。"""
    url = _get_secret("SUPABASE_URL")
    key = _get_secret("SUPABASE_KEY")
    if not url or not key:
        return None
    table = _get_secret("SUPABASE_TABLE") or _DEFAULT_TABLE
    return str(url).strip(), str(key).strip(), str(table).strip() or _DEFAULT_TABLE


@st.cache_resource(show_spinner=False)
def _cloud_client(url, key):
    """创建并缓存 Supabase 客户端（supabase 未安装时才报错，不影响本地回退）。"""
    try:
        from supabase import create_client
    except ImportError as exc:
        raise HistoryError("未安装 supabase 客户端，请先执行：pip install supabase") from exc
    try:
        return create_client(url, key)
    except Exception as exc:
        raise HistoryError(f"连接 Supabase 失败：{exc}") from exc


# ---------- 本地 history.json 读写（开发回退） ----------
def _load_local():
    if not _HISTORY_PATH.exists():
        return {}
    try:
        data = json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise HistoryError(f"本地 history.json 读取失败：{exc}") from exc
    return data if isinstance(data, dict) else {}


def _save_local(data):
    try:
        _HISTORY_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        raise HistoryError(f"本地 history.json 写入失败：{exc}") from exc


# ---------- 对外接口 ----------
def load_history(user_id: str) -> dict:
    """读取某个用户的全部历史权重：{food_id: weight}。

    本地回退时 history.json 为开发用共享文件，不区分 user_id。
    """
    config = _get_config()
    if not config:
        return _load_local()

    url, key, table = config
    client = _cloud_client(url, key)
    try:
        resp = (
            client.table(table)
            .select("food_id, weight")
            .eq("user_id", user_id)
            .execute()
        )
    except Exception as exc:
        raise HistoryError(f"读取云端历史偏好失败：{exc}") from exc

    history = {}
    for row in resp.data or []:
        food_id = row.get("food_id")
        if food_id:
            history[food_id] = int(row.get("weight") or 0)
    return history


def record_action(food_id: str, action: str, user_id: str) -> int:
    """记录一次用户反馈，返回该菜品的最新权重。

    :param food_id: 菜品 id，如 "D001"
    :param action: "view"（+1）或 "confirm"（+5），其他值不写入
    :param user_id: 匿名用户 id
    :return: 更新后的权重
    """
    delta = _ACTION_WEIGHT.get(action, 0)
    if not delta:
        return 0

    config = _get_config()
    if not config:
        history = _load_local()
        history[food_id] = history.get(food_id, 0) + delta
        _save_local(history)
        return history[food_id]

    url, key, table = config
    client = _cloud_client(url, key)
    try:
        resp = (
            client.table(table)
            .select("weight")
            .eq("user_id", user_id)
            .eq("food_id", food_id)
            .limit(1)
            .execute()
        )
        rows = resp.data or []
        new_weight = (int(rows[0].get("weight") or 0) if rows else 0) + delta
        client.table(table).upsert(
            {"user_id": user_id, "food_id": food_id, "weight": new_weight},
            on_conflict="user_id,food_id",
        ).execute()
    except Exception as exc:
        raise HistoryError(f"写入云端历史偏好失败：{exc}") from exc
    return new_weight


def clear_history(user_id: str) -> None:
    """删除某个用户的全部历史偏好记录。"""
    config = _get_config()
    if not config:
        _save_local({})
        return

    url, key, table = config
    client = _cloud_client(url, key)
    try:
        client.table(table).delete().eq("user_id", user_id).execute()
    except Exception as exc:
        raise HistoryError(f"清空云端历史偏好失败：{exc}") from exc
