"""校园美食推荐助手 - Streamlit 网页入口

只负责 UI（输入、按钮、展示），业务逻辑全部复用 core/ 下的原有模块。
必须通过 `streamlit run streamlit_app.py` 启动。
"""
import json
from pathlib import Path

import streamlit as st

from core.ai_utils import extract_profile, ai_pick, vprint
from core.rules import hard_filter, score_food

# ---------- 启动时只做一次无副作用的数据加载 ----------
@st.cache_data
def load_foods():
    path = Path(__file__).with_name("foods.json")
    return json.loads(path.read_text(encoding="utf-8"))


# ---------- 编排推荐流水线（与 CLI 版 app.recommend 完全一致）----------
def recommend(user_text, foods, excluded_ids=None):
    excluded_ids = excluded_ids or set()
    available_foods = [f for f in foods if f["id"] not in excluded_ids]
    if not available_foods:
        return True, [], "所有菜品都已经推荐过了，实在没得推荐啦~"

    # --- 第1步：AI 抽取画像 ---
    profile = extract_profile(user_text)
    if not profile:
        return False, [], "没太听懂，能再说一遍吗？"

    # --- 第2步：硬性过滤 ---
    filtered = hard_filter(available_foods, profile)
    if not filtered:
        return True, [], "没有符合条件的菜品，换个说法试试吧。"

    # --- 第3步：规则打分 Top5 ---
    scored = [(f, *score_food(f, profile)) for f in filtered]
    scored.sort(key=lambda x: x[1], reverse=True)
    top5 = scored[:5]

    # --- 第4步：AI 精选 3 个 ---
    picks = ai_pick([f for f, _, _ in top5], profile, user_text)
    if not picks:  # AI 失败 → 降级取规则 Top3
        picks = [(f, "；".join(rs) or "符合口味和预算") for f, _, rs in top5[:3]]

    return True, picks[:3], None


# ---------- 页面结构 ----------
st.set_page_config(page_title="校园美食推荐助手", page_icon="🍽️")
st.title("🍽️ 校园美食推荐助手")
st.caption("说一句今天的情况，AI 帮你挑好吃的")

foods = load_foods()

# 大文本输入框
user_text = st.text_area(
    "今天怎么样？",
    placeholder="比如：今天冷，想吃热乎的，预算20",
    height=100,
    label_visibility="collapsed",
)

# 开始推荐按钮 —— 核心护栏：只有点击按钮且输入非空时才调 AI
clicked = st.button("开始推荐", type="primary", use_container_width=True)

if clicked:
    stripped = user_text.strip()
    if not stripped:
        st.warning("请输入点什么再开始推荐~")
    else:
        with st.spinner("AI 正在为你挑选…"):
            ok, picks, msg = recommend(stripped, foods)
        if not ok:
            st.warning(msg)
        elif msg:
            st.info(msg)
        elif picks:
            st.subheader("今日推荐")
            for i, (food, reason) in enumerate(picks, 1):
                with st.container(border=True):
                    st.markdown(f"**{i}. {food['名称']}** （¥{food['价格']}）")
                    st.caption(reason)
