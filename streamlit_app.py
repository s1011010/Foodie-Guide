"""校园美食推荐助手 - Streamlit 网页入口

只负责 UI（输入、按钮、展示）与状态管理，业务逻辑全部复用 core/。
必须通过 `streamlit run streamlit_app.py` 启动。
"""
import json
import os
from pathlib import Path

import streamlit as st

from core.ai_utils import extract_profile, ai_pick, ask_about_recommendations, build_picks_context
from core.history_manager import record_action
from core.rules import hard_filter, score_food

# ---------- 启动时只做一次无副作用的数据加载 ----------
@st.cache_data 
def load_foods():
    path = Path(__file__).resolve().parent / "foods_V3.json"
    return json.loads(path.read_text(encoding="utf-8"))

# ---------- Session state 初始化 ----------
for key, default in [
    ("current_input", ""),          # 当前提交的有效输入文字
    ("excluded_ids", []),           # 已推荐过的菜品 id 列表
    ("last_picks", []),             # 最近一次展示的 3 个推荐
    ("last_filtered", []),          # 最近一次 hard_filter 结果
    ("last_profile", None),         # 最近一次抽取的画像
    ("cycle_notice", False),        # 换一批时是否发生循环（用于 toast）
    ("detail_food", None),          # 当前弹窗里的菜品 dict
    ("detail_reason", None),        # 当前弹窗里的推荐理由
    ("confirmed_food", None),       # 用户刚确认的菜品 dict（success 用，消耗后清空）
    ("condition_modified", False),  # 用户修改了输入但未重新点击开始推荐的标记
    ("followup_messages", []),      # 追问区的多轮历史 [{"role":..,"content":..}]
    ("picks_context_cache", []),    # 上次推荐菜品的精简 context（给追问用）
    ("focus_chat_input", False),    # 点击"就这个了"后置 True，触发 JS 聚焦 chat_input
    ("locked_food_id", None),       # 用户已"锁定"的菜品 id（就这个了），持久化到换推荐才清
]:
    if key not in st.session_state:
        st.session_state[key] = default


# ---------- 两个内部流水线函数（不改 core/）----------
def run_full_pipeline(user_text, foods, user_forbid=None):
    """完整走一遍四步流水线，返回 (ok, picks, filtered, profile, error_msg)。"""
    profile = extract_profile(user_text)
    if not profile:
        return False, [], [], None, "没太听懂，能再说一遍吗？"
    filtered = hard_filter(foods, profile, user_text=user_text, user_forbid=user_forbid)
    if not filtered:
        return True, [], filtered, profile, "没有符合条件的菜品，换个说法试试吧。"
    scored = [(f, *score_food(f, profile, user_text)) for f in filtered]
    scored.sort(key=lambda x: x[1], reverse=True)
    # 直接取规则分 Top3，确保最高分的菜品一定入选
    # （ai_pick 没纳入规则分，会漏掉真正的高分菜）
    picks = scored[:3]
    return True, picks, filtered, profile, None

def pick_next_batch(filtered, profile, user_text, excluded_ids):
    """只挑没推过的菜，最多 3 个；全部推完返回空列表，绝不重复推荐。
    走纯本地规则打分（不调大模型），秒出结果。
    返回 (picks, 是否已推完)。"""
    if not filtered:
        return [], True
    excluded = set(excluded_ids)
    fresh = [f for f in filtered if f["id"] not in excluded]
    if not fresh:
        return [], True
    scored = [(f, *score_food(f, profile, user_text)) for f in fresh]
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:3], False

# ---------- UI 小工具（不动业务逻辑）----------
_FOOD_EMOJI_MAP = [
    ("饮", "🥤"), ("奶茶", "🧋"), ("咖啡", "☕"), ("水", "💧"),
    ("火锅", "🍲"), ("锅", "🍲"), ("汤", "🍲"),
    ("面", "🍜"), ("粉", "🍜"), ("拉面", "🍜"),
    ("饭", "🍚"), ("盖浇", "🍚"),
    ("饺", "🥟"), ("包子", "🥟"), ("馒头", "🥟"),
    ("烤", "🍢"), ("串", "🍢"),
    ("炸鸡", "🍗"), ("鸡", "🍗"),
    ("沙拉", "🥗"), ("菜", "🥗"),
    ("甜点", "🍰"), ("蛋糕", "🍰"), ("冰淇淋", "🍦"),
    ("鱼", "🐟"), ("海鲜", "🦐"),
    ("披萨", "🍕"), ("三明治", "🥪"), ("汉堡", "🍔"),
]

def _food_emoji(name):
    for kw, emoji in _FOOD_EMOJI_MAP:
        if kw in name:
            return emoji
    return "🍽️"


@st.dialog("菜品详情")
def show_detail(food, score, reasons, foods):
    # ---- 菜品图片（居中，宽度 400px 上限）----
    image_path = Path(__file__).resolve().parent / "images" / f"{food['id']}.jpg"
    if image_path.exists():
        left_spacer, img_col, right_spacer = st.columns([1, 3, 1])
        with img_col:
            st.image(str(image_path), use_container_width=True, width=400)
    else:
        st.info("暂无图片")

    if food.get("推荐语"):
        st.markdown(
            f"<span style='font-family:SimSun,\"宋体\",serif;font-weight:bold;"
            f"font-size:18px;color:#5A3E1B;'>🍴 {food['推荐语']}</span>",
            unsafe_allow_html=True,
        )

    st.markdown(
        f"## {_food_emoji(food['名称'])} {food['名称']}　💰 ¥{food['价格']}"
        f" <span style='color:#FF6B35;font-size:22px;'>⭐ {score}分</span>",
        unsafe_allow_html=True,
    )
    display_reasons = reasons[:-1] if reasons and "最终得分" in reasons[-1] else reasons
    st.info("**推荐理由：**\n" + "  \n".join(f"• {r}" for r in display_reasons))
    st.divider()

    # 两列排布属性
    left, right = st.columns(2)
    attrs_left = [
        ("菜系", food.get("菜系")),
        ("品类", food.get("品类")),
        ("温度", food.get("温度")),
        ("辣度", food.get("辣度")),
    ]
    attrs_right = [
        ("口味", "、".join(food.get("口味", [])) or "—"),
        ("油腻度", food.get("油腻度")),
        ("距离", food.get("距离")),
        ("适宜场景", "、".join(food.get("适宜场景", [])) or "—"),
    ]
    with left:
        for k, v in attrs_left:
            st.write(f"**{k}：** {v or '—'}")
    with right:
        for k, v in attrs_right:
            st.write(f"**{k}：** {v or '—'}")

    # 健康标签 + 忌口
    if food.get("健康标签"):
        st.write(f"🏷️ **健康标签：** {'、'.join(food['健康标签'])}")
    if food.get("忌口标签"):
        st.write(f"⚠️ **注意：** {'、'.join(food['忌口标签'])}")

    # ---- 推荐搭配 ----
    pair_ids = food.get("推荐搭配") or []
    if pair_ids:
        pair_map = {f["id"]: f for f in foods}
        pairs = [pair_map[pid] for pid in pair_ids if pid in pair_map]
        if pairs:
            st.divider()
            st.write("🍽️ **推荐搭配**")
            cols = st.columns(len(pairs))
            for col, p in zip(cols, pairs):
                with col:
                    p_img = Path(__file__).resolve().parent / "images" / f"{p['id']}.jpg"
                    if p_img.exists():
                        st.image(str(p_img), use_container_width=True)
                    st.markdown(
                        f"{_food_emoji(p['名称'])} {p['名称']}　💰 ¥{p['价格']}"
                    )

    st.divider()
    if st.button("✅ 就这个了", type="primary", use_container_width=True):
        record_action(food["id"], "confirm")
        st.session_state.confirmed_food = food
        st.session_state.locked_food_id = food["id"]   # 锁定当前菜，后续追问重点围绕它
        st.session_state.detail_food = None
        st.session_state.detail_reason = None
        st.session_state.focus_chat_input = True
        st.toast("✅ 已为您记下！请在下方框内继续问我，比如『配个饮料』", icon="🎉")
        st.rerun()


# ---------- 页面结构 ----------
st.set_page_config(page_title="校园美食推荐助手", page_icon="🍽️")

st.markdown("""
<style>
    /* 整体背景换成暖暖的米黄色 */
    .stApp {
        background-color: #FFF8E7;
    }
    /* 输入框背景稍微加深一点 */
    .stTextArea textarea,
    .stTextInput input {
        background-color: #F3EAD3 !important;
        resize: none !important;
    }
    /* 侧边栏也跟上，保持一致 */
    section[data-testid="stSidebar"] {
        background-color: #FFF5E1;
    }
</style>
""", unsafe_allow_html=True)

st.title("🍽️ 校园美食推荐助手")
st.caption("说一句今天的情况，AI 帮你挑好吃的")

foods = load_foods()

# 输入区：st.text_input 在 st.form 里天然支持 Enter 提交
with st.form("recommend_form", border=False):
    # 主输入框
    user_text = st.text_area(
        "今天怎么样？",
        placeholder="比如：今天冷，想吃热乎的，预算20",
        label_visibility="collapsed",
        height=100,
        key="user_text_input",
    )

    # 手动忌口输入框（单行）
    forbid_text = st.text_input(
        "🚫 有什么忌口吗？（用逗号分隔，如：香菜,牛肉）",
        placeholder="有什么忌口的吗？（如：香菜,牛肉）",
        label_visibility="collapsed",
        key="forbid_input",
    )

    # 开始推荐按钮（form_submit_button：Enter 自动触发）
    start_clicked = st.form_submit_button(
        "🍽️ 开始推荐", type="primary", use_container_width=True
    )

# 解析忌口文本
user_forbid = [w.strip() for w in forbid_text.replace("，", ",").split(",") if w.strip()]

# 换一批按钮（独立在 form 外）
retry_clicked = st.button("🔄 换一批", use_container_width=True)

# ---- 开始推荐分支 ----
if start_clicked:
    stripped = user_text.strip()
    if not stripped:
        st.warning("请输入点什么再开始推荐~")
    else:
        st.session_state.condition_modified = False
        if stripped != st.session_state.current_input:
            st.session_state.excluded_ids = []
            st.session_state.current_input = stripped
        pool = [f for f in foods if f["id"] not in st.session_state.excluded_ids]
        if not pool:
            st.info("符合条件的菜都推完啦，换个词再问问我吧！")
            st.session_state.last_picks = []
        else:
            with st.spinner("AI 正在为你挑选…"):
                ok, picks, filtered, profile, msg = run_full_pipeline(stripped, pool, user_forbid=user_forbid)
            if not ok:
                st.warning(msg)
                st.session_state.last_picks = []
            elif msg:
                st.info(msg)
                st.session_state.last_picks = []
            elif picks:
                st.session_state.last_picks = picks
                st.session_state.last_filtered = filtered
                st.session_state.last_profile = profile
                st.session_state.picks_context_cache = build_picks_context(picks)
                st.session_state.followup_messages = []   # 换了新推荐，追问历史清空
                st.session_state.locked_food_id = None     # 锁定的菜失效，跟着清
                for food, _, _ in picks:
                    if food["id"] not in st.session_state.excluded_ids:
                        st.session_state.excluded_ids.append(food["id"])

# ---- 换一批分支 ----
if retry_clicked:
    if not st.session_state.last_filtered or not st.session_state.last_profile:
        st.warning("请先输入需求点击开始推荐，然后再换哦！")
    else:
        with st.spinner("AI 再挑一批…"):
            picks, exhausted = pick_next_batch(
                st.session_state.last_filtered,
                st.session_state.last_profile,
                st.session_state.current_input,
                st.session_state.excluded_ids,
            )
        if picks:
            st.session_state.last_picks = picks
            st.session_state.picks_context_cache = build_picks_context(picks)
            st.session_state.followup_messages = []   # 换了新推荐，追问历史清空
            st.session_state.locked_food_id = None     # 锁定的菜失效，跟着清
            for food, _, _ in picks:
                if food["id"] not in st.session_state.excluded_ids:
                    st.session_state.excluded_ids.append(food["id"])
            st.session_state.cycle_notice = False
        else:
            st.session_state.cycle_notice = exhausted

# ---- 展示区 ----
if st.session_state.last_picks:
    st.subheader("今日推荐")
    for i, (food, score, reasons) in enumerate(st.session_state.last_picks, 1):
        with st.container(border=True):
            st.markdown(
                f"**{i}. {_food_emoji(food['名称'])} {food['名称']}** （¥{food['价格']}）"
                f" <span style='color:#FF6B35;font-weight:bold;'>⭐ {score}分</span>",
                unsafe_allow_html=True,
            )
            if food.get("推荐语"):
                st.markdown(
                    f"<span style='font-family:SimSun,\"宋体\",serif;font-weight:bold;"
                    f"font-size:16px;color:#5A3E1B;'>🍴 {food['推荐语']}</span>",
                    unsafe_allow_html=True,
                )
            col1, col2 = st.columns([1, 2])
            image_path = str(Path(__file__).resolve().parent / "images" / f"{food['id']}.jpg")
            with col1:
                if os.path.exists(image_path):
                    st.image(image_path, use_container_width=True)
                else:
                    st.info("暂无图片")
            with col2:
                display_reasons = reasons[:-1] if reasons and "最终得分" in reasons[-1] else reasons
                reason_text = "  \n".join(f"• {r}" for r in display_reasons)
                st.info(reason_text)
            left_b, right_b = st.columns(2)
            with left_b:
                if st.button("🔎 查看详情", key=f"detail_{food['id']}", use_container_width=True):
                    record_action(food["id"], "view")
                    st.session_state.detail_food = food
                    st.session_state.detail_reason = reasons
                    show_detail(food, score, reasons, foods)
            with right_b:
                if st.button("✅ 就这个了", key=f"confirm_{food['id']}", type="primary", use_container_width=True):
                    record_action(food["id"], "confirm")
                    st.session_state.confirmed_food = food
                    st.session_state.locked_food_id = food["id"]   # 锁定当前菜，后续追问重点围绕它
                    st.session_state.detail_food = None
                    st.session_state.detail_reason = None
                    st.session_state.focus_chat_input = True
                    st.toast("✅ 已为您记下！请在下方框内继续问我，比如『配个饮料』", icon="🎉")
                    st.rerun()

    # ---------- 追问 / 多轮对话区 ----------
    if st.session_state.picks_context_cache:
        st.divider()
        head_col, reset_col = st.columns([6, 1])
        with head_col:
            st.subheader("💬 追问一下")
            st.caption("围绕这 3 个推荐继续问，比如：哪个热量低？帮我配个喝的？")
        with reset_col:
            if st.button("🔄 开启新话题", use_container_width=True, help="清空对话历史，保留今日推荐菜品"):
                st.session_state.followup_messages = []
                st.rerun()

        # 用户刚点击"就这个了"，在聊天框上方加一句绿色提示
        if st.session_state.get("focus_chat_input"):
            st.success("✅ 已确认，请在下方输入框继续追问我~")
            st.session_state.focus_chat_input = False

        # 历史消息渲染（每次 rerun 都从 session_state 重新画）
        for msg in st.session_state.followup_messages:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

        follow_up = st.chat_input(
            "想要搭配菜品吗？或者问问别的…",
            key="followup_chat",
        )
        if follow_up and follow_up.strip():
            text = follow_up.strip()
            st.session_state.followup_messages.append({"role": "user", "content": text})
            history_tuples = [
                (m["role"], m["content"])
                for m in st.session_state.followup_messages[:-1]
            ]
            with st.spinner("AI 思考中…"):
                # 找出锁定的菜品（如果有），告诉 AI 重点围绕它回答
                locked_food = None
                _lid = st.session_state.get("locked_food_id")
                if _lid:
                    for _f in st.session_state.picks_context_cache:
                        if _f["id"] == _lid:
                            locked_food = _f
                            break
                answer = ask_about_recommendations(
                    prev_user_text=st.session_state.current_input,
                    picks_context=st.session_state.picks_context_cache,
                    follow_up=text,
                    history=history_tuples[-6:],
                    locked_food=locked_food,
                )
            if answer:
                st.session_state.followup_messages.append({"role": "assistant", "content": answer})
            else:
                st.session_state.followup_messages.append({
                    "role": "assistant",
                    "content": "抱歉，我一时没答上来…可以换个说法试试吗？",
                })
            st.rerun()

elif st.session_state.condition_modified:
    st.caption("*条件已修改，请重新点击【开始推荐】*")

# ---- 换一批 toast ----
if st.session_state.cycle_notice:
    st.toast("符合条件的菜都推完啦，换个词再问问我吧！", icon="⚠️")
    st.session_state.cycle_notice = False

# ---- 用户确认 success ----
if st.session_state.confirmed_food:
    f = st.session_state.confirmed_food
    st.success(f"太棒了！已为您记下「{f['名称']}」（¥{f['价格']}），下次优先推荐 ✨")
    st.session_state.confirmed_food = None
