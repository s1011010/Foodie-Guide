"""校园美食推荐助手 - Streamlit 网页入口

只负责 UI（输入、按钮、展示）与状态管理，业务逻辑全部复用 core/。
必须通过 `streamlit run streamlit_app.py` 启动。
"""
import json
from pathlib import Path

import streamlit as st

from core.ai_utils import extract_profile, ai_pick
from core.history_manager import record_action
from core.rules import hard_filter, score_food

# ---------- 启动时只做一次无副作用的数据加载 ----------
@st.cache_data
def load_foods():
    path = Path(__file__).resolve().parent / "foods_V2.json"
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
]:
    if key not in st.session_state:
        st.session_state[key] = default

# ---------- 两个内部流水线函数（不改 core/）----------
def run_full_pipeline(user_text, foods, user_forbid=None):
    """完整走一遍四步流水线，返回 (ok, picks, filtered, profile, error_msg)。"""
    profile = extract_profile(user_text)
    if not profile:
        return False, [], [], None, "没太听懂，能再说一遍吗？"
    filtered = hard_filter(foods, profile, user_forbid=user_forbid)
    if not filtered:
        return True, [], filtered, profile, "没有符合条件的菜品，换个说法试试吧。"
    scored = [(f, *score_food(f, profile, user_text)) for f in filtered]
    scored.sort(key=lambda x: x[1], reverse=True)
    top5 = scored[:5]
    # 建 id → (score, reasons) 映射，把 ai_pick 返回的 food 查回打分详情
    top5_scores = {f["id"]: (s, rs) for f, s, rs in top5}
    ai_result = ai_pick([f for f, _, _ in top5], profile, user_text)
    if ai_result:  # AI 成功 → 合并成三元组 (food, score, reasons)
        picks = [(f, *top5_scores[f["id"]]) for f, _ in ai_result]
    else:  # AI 失败 → 降级取规则 Top3，直接用 scored 三元组
        picks = [(f, s, rs) for f, s, rs in top5[:3]]
    return True, picks[:3], filtered, profile, None

def pick_next_batch(filtered, profile, user_text, excluded_ids):
    """从 filtered 里排除已推荐 id，挑下一批 3 个；剩余不足 3 个时允许重复。
    走纯本地规则打分（不调大模型），秒出结果。
    返回 (picks, 是否循环)。"""
    remaining = [f for f in filtered if f["id"] not in excluded_ids]
    cycled = len(remaining) < 3
    pool = remaining if not cycled else filtered
    if not pool:
        return [], False
    scored = [(f, *score_food(f, profile, user_text)) for f in pool]
    scored.sort(key=lambda x: x[1], reverse=True)
    picks = scored[:3]  # 直接用三元组 (food, score, reasons)
    return picks, cycled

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
def show_detail(food, score, reasons):
    st.markdown(
        f"## {_food_emoji(food['名称'])} {food['名称']}　💰 ¥{food['价格']}"
        f" <span style='color:#FF6B35;font-size:22px;'>⭐ {score}分</span>",
        unsafe_allow_html=True,
    )
    display_reasons = reasons[:-1] if reasons and "最终得分" in reasons[-1] else reasons
    st.info("**推荐理由：**\n" + "  \n".join(f"• {r}" for r in display_reasons))
    st.divider()

    # 两列排布属性，挑关键字段展示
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

    # 健康标签 + 忌口，两行占满
    if food.get("健康标签"):
        st.write(f"🏷️ **健康标签：** {'、'.join(food['健康标签'])}")
    if food.get("忌口标签"):
        st.write(f"⚠️ **注意：** {'、'.join(food['忌口标签'])}")

    st.divider()
    if st.button("✅ 就这个了", type="primary", use_container_width=True):
        record_action(food["id"], "confirm")
        st.session_state.confirmed_food = food
        st.session_state.detail_food = None
        st.session_state.detail_reason = None
        st.rerun()


# ---------- 页面结构 ----------
st.set_page_config(page_title="校园美食推荐助手", page_icon="🍽️")

st.markdown("""
<style>
    /* 整体背景换成暖暖的米黄色 */
    .stApp {
        background-color: #FFF8E7;
    }
    /* 输入框背景稍微加深一点，和页面背景区分开 */
    .stTextArea textarea,
    .stTextInput input {
        background-color: #F3EAD3 !important;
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

# 大文本输入框
user_text = st.text_area(
    "今天怎么样？",
    placeholder="比如：今天冷，想吃热乎的，预算20",
    height=100,
    label_visibility="collapsed",
)

# 手动忌口输入框（可选，按逗号切分）
forbid_text = st.text_input(
    "🚫 有什么忌口吗？（用逗号分隔，如：香菜,牛肉）",
    placeholder="有什么忌口的吗？（如：香菜,牛肉）",
    label_visibility="collapsed",
)
# 解析忌口文本：按中英文逗号切分，去空格，去空串
user_forbid = [w.strip() for w in forbid_text.replace("，", ",").split(",") if w.strip()]

# 按钮行：左右并排，都始终显示
col_start, col_retry = st.columns(2)
with col_start:
    start_clicked = st.button("🍽️ 开始推荐", type="primary", use_container_width=True)
with col_retry:
    retry_clicked = st.button("🔄 换一批", use_container_width=True)

# ---- 开始推荐分支 ----
if start_clicked:
    stripped = user_text.strip()
    if not stripped:
        st.warning("请输入点什么再开始推荐~")
    else:
        # 输入变化 → 清空已推荐记录
        if stripped != st.session_state.current_input:
            st.session_state.excluded_ids = []
            st.session_state.current_input = stripped
        with st.spinner("AI 正在为你挑选…"):
            ok, picks, filtered, profile, msg = run_full_pipeline(stripped, foods, user_forbid=user_forbid)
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
            for food, _, _ in picks:
                if food["id"] not in st.session_state.excluded_ids:
                    st.session_state.excluded_ids.append(food["id"])

# ---- 换一批分支 ----
if retry_clicked:
    if not st.session_state.last_filtered or not st.session_state.last_profile:
        st.warning("请先输入需求点击开始推荐，然后再换哦！")
    else:
        with st.spinner("AI 再挑一批…"):
            picks, cycled = pick_next_batch(
                st.session_state.last_filtered,
                st.session_state.last_profile,
                st.session_state.current_input,
                st.session_state.excluded_ids,
            )
        if picks:
            st.session_state.last_picks = picks
            for food, _, _ in picks:
                if food["id"] not in st.session_state.excluded_ids:
                    st.session_state.excluded_ids.append(food["id"])
            st.session_state.cycle_notice = cycled

# ---- 展示区（每次渲染都看 state，刷新就能看到最新）----
if st.session_state.last_picks:
    st.subheader("今日推荐")
    for i, (food, score, reasons) in enumerate(st.session_state.last_picks, 1):
        with st.container(border=True):
            st.markdown(
                f"**{i}. {_food_emoji(food['名称'])} {food['名称']}** （¥{food['价格']}）"
                f" <span style='color:#FF6B35;font-weight:bold;'>⭐ 推荐指数：{score}分</span>",
                unsafe_allow_html=True,
            )
            display_reasons = reasons[:-1] if reasons and "最终得分" in reasons[-1] else reasons
            reason_text = "  \n".join(f"• {r}" for r in display_reasons)
            st.info(reason_text)
            if st.button("🔎 看看详情", key=f"detail_{food['id']}", use_container_width=True):
                record_action(food["id"], "view")
                st.session_state.detail_food = food
                st.session_state.detail_reason = reasons
                show_detail(food, score, reasons)

# ---- 换一批后触发 toast ----
if st.session_state.cycle_notice:
    st.toast("符合条件的菜都推完啦，换个词再问问我吧！", icon="⚠️")
    st.session_state.cycle_notice = False  # 消耗掉，避免反复弹出

# ---- 用户确认菜品 → success 提示（消耗 confirmed_food）----
if st.session_state.confirmed_food:
    f = st.session_state.confirmed_food
    st.success(f"太棒了！已为您记下「{f['名称']}」（¥{f['价格']}），下次优先推荐 ✨")
    st.session_state.confirmed_food = None