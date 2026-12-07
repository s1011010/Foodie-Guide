"""校园美食推荐助手 - Streamlit 网页入口"""
import json
import os
import re
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from core.ai_utils import extract_profile, ask_about_recommendations_stream, build_picks_context
from core.history_manager import record_action
from core.rules import hard_filter, score_food

@st.cache_data 
def load_foods():
    path = Path(__file__).resolve().parent / "foods_v3.json"
    return json.loads(path.read_text(encoding="utf-8"))

# ---------- Session state 初始化 ----------
for key, default in [
    ("current_input", ""),
    ("all_scored_results", []),       
    ("current_batch_index", 0),       
    ("last_picks", []),               
    ("cycle_notice", False),
    ("detail_food", None),
    ("detail_reason", None),
    ("detail_score", None),
    ("open_detail", False),
    ("close_detail", False),
    ("confirmed_food", None),
    ("condition_modified", False),
    ("followup_messages", []),
    ("picks_context_cache", []),
    ("focus_chat_input", False),
    ("locked_food_id", None),
    ("selected_food", None),
    ("pending_question", None),
]:
    if key not in st.session_state:
        st.session_state[key] = default


# ---------- UI 小工具 ----------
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

def _score_label(score):
    display_score = min(score, 100)
    return f"⭐ {display_score}分" + (" (满分)" if display_score >= 100 else "")

def _badge_row(label, items, bg, border, color, prefix=""):
    items = [str(i) for i in (items or []) if str(i).strip()]
    if not items:
        return
    tags = "".join(
        f"<span style='display:inline-block;margin:3px 6px 3px 0;padding:3px 10px;"
        f"border-radius:12px;background:{bg};border:1px solid {border};"
        f"color:{color};font-size:13px;'>{prefix}{item}</span>"
        for item in items
    )
    st.markdown(f"**{label}：** {tags}", unsafe_allow_html=True)


@st.dialog("菜品详情")
def show_detail(food, score, reasons, foods):
    # 弹窗内容统一放占位符里重绘，避免多次打开后残留旧元素（价格变黑、重复按钮等）
    body = st.empty()
    with body.container():
        _render_detail_body(food, score, reasons, foods)


def _render_detail_body(food, score, reasons, foods):
    image_path = Path(__file__).resolve().parent / "images" / f"{food['id']}.jpg"
    if image_path.exists():
        left_spacer, img_col, right_spacer = st.columns([1, 3, 1])
        with img_col:
            st.image(str(image_path), width=400)
    else:
        st.caption("🍽️ 暂无图片")

    if food.get("推荐语"):
        st.markdown(
            f"<span style='font-family:SimSun,\"宋体\",serif;font-weight:bold;"
            f"font-size:18px;color:#5A3E1B;'>🍴 {food['推荐语']}</span>",
            unsafe_allow_html=True,
        )

    st.markdown(
        f"## {_food_emoji(food['名称'])} {food['名称']}　💰 ¥{food['价格']}"
        f" <span style='color:#FF6B35;font-size:22px;'>{_score_label(score)}</span>",
        unsafe_allow_html=True,
    )
    st.info("**推荐依据与打分明细：**\n" + "  \n".join(f"• {r}" for r in reasons))
    st.divider()

    big_cat = food.get("品类大类")
    sub_cat = food.get("品类")
    if big_cat and big_cat == sub_cat:
        cat_display = big_cat
    elif big_cat:
        cat_display = f"{big_cat} / {sub_cat}" if sub_cat else big_cat
    else:
        cat_display = sub_cat or ""

    big_cuisine = food.get("菜系大类")
    cuisine = food.get("菜系")
    if big_cuisine and cuisine and big_cuisine != cuisine:
        cuisine_display = f"{big_cuisine} / {cuisine}"
    else:
        cuisine_display = cuisine or big_cuisine or ""

    attrs_left = [
        ("品类", cat_display),
        ("菜系", cuisine_display),
        ("价格区间", food.get("价格区间")),
        ("温度", food.get("温度")),
    ]
    attrs_right = [
        ("辣度", food.get("辣度")),
        ("油腻度", food.get("油腻度")),
    ]
    left, right = st.columns(2)
    with left:
        for k, v in [(k, v) for k, v in attrs_left if v]:
            st.write(f"**{k}：** {v}")
    with right:
        for k, v in [(k, v) for k, v in attrs_right if v]:
            st.write(f"**{k}：** {v}")

    _badge_row("口味", food.get("口味"), "#FFF7ED", "#FDBA74", "#C2410C")
    _badge_row("适宜场景", food.get("适宜场景"), "#F5F3FF", "#C4B5FD", "#6D28D9")
    _badge_row("适合人群", food.get("适合人群"), "#EFF6FF", "#93C5FD", "#1D4ED8")
    _badge_row("就餐方式", food.get("就餐方式"), "#ECFDF5", "#6EE7B7", "#047857")
    _badge_row("健康标签", food.get("健康标签"), "#F0FDF4", "#86EFAC", "#15803D")
    _badge_row("可定制", food.get("可定制"), "#F3F4F6", "#D1D5DB", "#374151", "＋")

    mains = food.get("主要食材") or []
    contains = food.get("含食材") or []
    if mains:
        st.markdown(
            "**主要食材：** " + "".join(
                f"<span style='display:inline-block;margin:3px 6px 3px 0;padding:3px 10px;"
                f"border-radius:12px;background:#FFF1D6;border:1px solid #F0C987;"
                f"color:#5A3E1B;font-size:13px;font-weight:600;'>{item}</span>"
                for item in mains
            ),
            unsafe_allow_html=True,
        )
    if contains:
        st.caption("含食材：" + "、".join(contains))

    _badge_row("忌口提醒", food.get("忌口标签"), "#FEF2F2", "#FCA5A5", "#B91C1C", "⚠️ ")

    pair_ids = food.get("推荐搭配") or []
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
                    st.image(str(p_img), width=160)
                st.markdown(
                    "<div style='display:inline-block;padding:8px 14px;border-radius:16px;"
                    "background:#FFF1D6;border:1px solid #F0C987;font-weight:600;"
                    "color:#5A3E1B;'>"
                    f"➕ {p['名称']} <span style='color:#FF6B35;'>(¥{p['价格']})</span></div>",
                    unsafe_allow_html=True,
                )

    st.divider()
    if st.button(
        "✅ 就这个了",
        key=f"confirm_in_dialog_{food['id']}",
        type="primary",
        use_container_width=True,
    ):
        record_action(food["id"], "confirm")
        st.session_state.confirmed_food = food
        st.session_state.selected_food = food            
        st.session_state.locked_food_id = food["id"]     
        st.session_state.detail_food = None
        st.session_state.detail_reason = None
        st.session_state.detail_score = None
        st.session_state.close_detail = True
        st.session_state.focus_chat_input = True
        st.toast("✅ 已为您记下！请在下方框内继续问我，比如『配个饮料』", icon="🎉")
        st.rerun()


# ---------- 页面结构 ----------
st.set_page_config(page_title="校园美食推荐助手", page_icon="🍽️")

st.markdown("""
<style>
    .stApp { background-color: #FFF8E7; }
    
    /* 大框和忌口小框的边框 */
    .stTextArea textarea, .stTextInput input {
        background-color: #F3EAD3 !important;
        resize: none !important;
        border: 2px solid #FFB08A !important;
        border-radius: 10px !important;
    }
    .stTextArea textarea:focus, .stTextInput input:focus {
        border: 2px solid #FF6B35 !important;
        box-shadow: 0 0 8px rgba(255, 107, 53, 0.2) !important;
    }
    
    section[data-testid="stSidebar"] { background-color: #FFF5E1; }
    
    /* 追问输入框的边框 */
    div[data-testid="stChatInput"] {
        border: 2px solid #FFB08A !important;
        border-radius: 12px !important;
        background-color: #FFFFFF !important;
    }
    div[data-testid="stChatInput"]:focus-within {
        border: 2px solid #FF6B35 !important;
        box-shadow: 0 0 8px rgba(255, 107, 53, 0.2) !important;
    }
</style>
""", unsafe_allow_html=True)

st.title("🍽️ 校园美食推荐助手")
st.caption("说一句今天的情况，AI 帮你挑好吃的")

foods = load_foods()

user_text = st.text_area(
    "今天怎么样？",
    placeholder="比如：今天冷，想吃热乎的，预算20",
    label_visibility="collapsed",
    height=100,
    key="user_text_input",
)

forbid_text = st.text_input(
    "🚫 有什么忌口吗？（用逗号分隔，如：香菜,牛肉）",
    placeholder="有什么忌口的吗？（如：香菜,牛肉）",
    label_visibility="collapsed",
    key="forbid_input",
)

start_clicked = st.button("🍽️ 开始推荐", type="primary", use_container_width=True)

user_forbid = [w.strip() for w in forbid_text.replace("，", ",").split(",") if w.strip()]
retry_clicked = st.button("🔄 换一批", use_container_width=True)

# ---- 核心逻辑：如果输入框为空，直接清空历史，不显示任何卡片 ----
if not user_text.strip():
    st.session_state.all_scored_results = []
    st.session_state.current_batch_index = 0
    st.session_state.selected_food = None
    st.session_state.picks_context_cache = []
    st.session_state.current_input = ""
    st.session_state.followup_messages = []
    st.session_state.locked_food_id = None

# ---- 点击开始推荐 ----
if start_clicked:
    stripped = user_text.strip()
    if not stripped:
        st.warning("请输入点什么再开始推荐~")
    else:
        conflict_words = [w for w in user_forbid if w in stripped]
        if conflict_words:
            st.warning(f"⚠️ 意图冲突提醒：您的主输入中想找『{'、'.join(conflict_words)}』，但又将其设为了忌口。这会让系统左右为难，请修改您的条件！")
            st.session_state.all_scored_results = []
        else:
            st.session_state.condition_modified = False
            st.session_state.current_input = stripped
            st.session_state.current_batch_index = 0
            
            with st.spinner("正在按规则打分并生成排行榜…"):
                profile = extract_profile(stripped)
                if not profile:
                    st.warning("没太听懂，能再说一遍吗？")
                    st.session_state.all_scored_results = []
                else:
                    filtered = hard_filter(foods, profile, user_text=stripped, user_forbid=user_forbid)
                    
                    if user_forbid and filtered:
                        safe_filtered = []
                        for f in filtered:
                            ingredients = f.get("含食材", []) + f.get("主要食材", []) + f.get("忌口标签", [])
                            hit = False
                            for forbid in user_forbid:
                                if any(forbid in str(item) for item in ingredients):
                                    hit = True
                                    break
                            if not hit:
                                safe_filtered.append(f)
                        filtered = safe_filtered

                    if not filtered:
                        st.info("没有符合条件的菜品，换个说法试试吧。")
                        st.session_state.all_scored_results = []
                    else:
                        scored = []
                        for f in filtered:
                            res = score_food(f, profile, stripped)
                            if isinstance(res, tuple) and len(res) >= 2:
                                raw_score, reasons = res[0], res[1]
                                details = res[2] if len(res) > 2 else {}
                            else:
                                raw_score, reasons = res, []
                                details = {}
                            
                            hist_score = details.get("history_score", 0)
                            if not hist_score:
                                for r in reasons:
                                    if "历史偏好" in r:
                                        match = re.search(r'\+(\d+)', r)
                                        if match:
                                            hist_score = int(match.group(1))
                                            break
                            
                            scored.append((f, raw_score, hist_score, reasons))
                        
                        scored.sort(key=lambda x: (x[1], x[2]), reverse=True)
                        
                        st.session_state.all_scored_results = [(f, s, r) for f, s, h, r in scored]
                        st.session_state.picks_context_cache = build_picks_context(st.session_state.all_scored_results[:3])
                        st.session_state.followup_messages = []
                        st.session_state.locked_food_id = None
                        st.session_state.selected_food = None

# ---- 换一批 ----
if retry_clicked:
    if not st.session_state.all_scored_results:
        st.warning("请先输入需求点击开始推荐，然后再换哦！")
    else:
        st.session_state.current_batch_index += 3
        st.session_state.picks_context_cache = build_picks_context(
            st.session_state.all_scored_results[st.session_state.current_batch_index : st.session_state.current_batch_index+3]
        )
        st.session_state.followup_messages = []
        st.session_state.locked_food_id = None
        st.session_state.selected_food = None
        st.session_state.cycle_notice = False

# ---- 展示区 ----
all_res = st.session_state.all_scored_results
idx = st.session_state.current_batch_index

# 用空占位符承载推荐卡片：没有结果时会自动清空旧卡片
results_area = st.empty()
# 追问区同样放在占位符里，输入被清空时一并消失
follow_area = st.empty()

if all_res:
    if idx >= len(all_res):
        with results_area.container():
            st.info("符合条件的菜都推完啦，换个词再问问我吧！")
        st.session_state.current_batch_index -= 3 
    else:
        with results_area.container():
            st.subheader("今日推荐")
            current_picks = all_res[idx : idx+3]

            for i, (food, score, reasons) in enumerate(current_picks, 1):
                with st.container(border=True):
                    st.markdown(
                        f"**{i}. {_food_emoji(food['名称'])} {food['名称']}** （¥{food['价格']}）"
                        f" <span style='color:#FF6B35;font-weight:bold;'>{_score_label(score)}</span>",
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
                            st.image(image_path, width=200)
                        else:
                            st.markdown(
                                "<div style='height:130px;display:flex;align-items:center;"
                                "justify-content:center;background:#F3EAD3;border-radius:12px;"
                                "color:#9C8A6B;'>🍽️ 暂无图片</div>",
                                unsafe_allow_html=True,
                            )
                    with col2:
                        display_reasons = [
                            r for r in reasons
                            if not r.startswith(("基础分", "最终总分", "最终得分"))
                            and r != "(已达满分区)"
                        ]
                        st.markdown("**推荐理由**")
                        st.markdown("\n".join(f"- {r}" for r in display_reasons))
                    left_b, right_b = st.columns(2)
                    with left_b:
                        if st.button("🔎 查看详情", key=f"detail_{food['id']}", use_container_width=True):
                            record_action(food["id"], "view")
                            st.session_state.detail_food = food
                            st.session_state.detail_score = score
                            st.session_state.detail_reason = reasons
                            st.session_state.open_detail = True
                            st.rerun()
                    with right_b:
                        if st.button("✅ 就这个了", key=f"confirm_{food['id']}", type="primary", use_container_width=True):
                            record_action(food["id"], "confirm")
                            st.session_state.confirmed_food = food
                            st.session_state.selected_food = food            
                            st.session_state.locked_food_id = food["id"]     
                            st.session_state.detail_food = None
                            st.session_state.detail_reason = None
                            st.session_state.focus_chat_input = True
                            st.toast("✅ 已为您记下！请在下方框内继续问我，比如『配个饮料』", icon="🎉")
                            st.rerun()

    # ---- 追问区 ----
    selected = st.session_state.selected_food
    if selected and st.session_state.picks_context_cache:
        with follow_area.container():
            st.divider()
            head_col, reset_col = st.columns([6, 1])
            with head_col:
                st.subheader("💬 追问一下")
                st.markdown(f"**当前已选择：{selected['名称']}（¥{selected['价格']}）**")
                st.caption("围绕这道菜继续问，比如：配个喝的？热量高吗？")
            with reset_col:
                if st.button("🔄 开启新话题", use_container_width=True, help="清空对话历史，保留当前已选菜品"):
                    st.session_state.followup_messages = []
                    st.rerun()

            if st.session_state.get("focus_chat_input"):
                st.success("✅ 已确认，请在下方输入框继续追问我~")
                st.session_state.focus_chat_input = False

            for msg in st.session_state.followup_messages:
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])

            # AI 回答的占位区放在输入框“上方”：
            # 流式文字往下长，输入框始终在回答下方，并随内容变长自动下移
            answer_area = st.empty()

            follow_up = st.chat_input("想要搭配菜品吗？或者问问别的…", key="followup_chat")
            if follow_up and follow_up.strip():
                # 先把用户问题记下并立即重跑一次，保证问题气泡先渲染到回答上方
                st.session_state.followup_messages.append({"role": "user", "content": follow_up.strip()})
                st.session_state.pending_question = follow_up.strip()
                st.rerun()

            pending = st.session_state.get("pending_question")
            if pending:
                st.session_state.pending_question = None
                history_tuples = [(m["role"], m["content"]) for m in st.session_state.followup_messages[:-1]]

                locked_food = None
                _lid = st.session_state.get("locked_food_id")
                if _lid:
                    for _f in st.session_state.picks_context_cache:
                        if _f["id"] == _lid:
                            locked_food = _f
                            break

                # 流式输出到输入框上方的占位区
                with answer_area.container():
                    with st.chat_message("assistant"):
                        try:
                            answer = st.write_stream(ask_about_recommendations_stream(
                                prev_user_text=st.session_state.current_input,
                                picks_context=st.session_state.picks_context_cache,
                                follow_up=pending,
                                history=history_tuples[-4:],
                                locked_food=locked_food,
                            ))
                        except Exception:
                            answer = ""
                if not answer:
                    answer = "抱歉，我一时没答上来…可以换个说法试试吗？"
                st.session_state.followup_messages.append({"role": "assistant", "content": answer})
                st.rerun()

elif st.session_state.condition_modified:
    st.caption("*条件已修改，请重新点击【开始推荐】*")

if st.session_state.cycle_notice:
    st.toast("符合条件的菜都推完啦，换个词再问问我吧！", icon="⚠️")
    st.session_state.cycle_notice = False

if st.session_state.confirmed_food:
    f = st.session_state.confirmed_food
    st.success(f"太棒了！已为您记下「{f['名称']}」（¥{f['价格']}），下次优先推荐 ✨")
    st.session_state.confirmed_food = None

# ---- 菜品详情弹窗：固定入口渲染 ----
# 所有卡片共用同一个弹窗位置，避免每张卡片各建一个弹窗导致内容叠加
# （表现为价格颜色不一致、出现两个“就这个了”、一个框里两个菜名）
if st.session_state.pop("open_detail", False) and st.session_state.get("detail_food"):
    show_detail(
        st.session_state.detail_food,
        st.session_state.get("detail_score") or 0,
        st.session_state.get("detail_reason") or [],
        foods,
    )

# 一次性关闭请求：确认选菜后让前端把偶发残留的弹窗关掉
if st.session_state.pop("close_detail", False):
    st.markdown(
        '<div id="st-close-dialog-request" style="display:none"></div>',
        unsafe_allow_html=True,
    )

# ---------- 极简快捷键（大框、小框：Enter 直接开始推荐；Ctrl+Enter 换行）----------
js_script = """
<script>
(function() {
    const doc = window.parent.document;
    const BIND = 'enterToStart';
    // 每次 iframe（Streamlit 重跑会重建 components iframe）都用唯一令牌重新绑定，
    // 避免旧上下文失效后残留的 dataset 标记导致新上下文跳过绑定
    const TOKEN = 'v' + Date.now() + Math.random().toString(36).slice(2, 6);
    let ctl = null;

    // 只允许最新活跃的上下文处理按键，避免多个残留 iframe 重复处理（如 Ctrl+Enter 插入两条换行）
    function isActive() {
        return window.parent.__enterStartToken === TOKEN;
    }

    // 点击“开始推荐”按钮（带重试：blur 提交后 Streamlit 可能重跑，按钮会被重建）
    function clickStart(tries) {
        tries = tries || 0;
        const btns = Array.from(doc.querySelectorAll('button'));
        const submitBtn = btns.find(b => b.innerText && b.innerText.includes('开始推荐'));
        if (submitBtn && submitBtn.isConnected) {
            submitBtn.click();
            return;
        }
        if (tries < 25) setTimeout(() => clickStart(tries + 1), 100);
    }

    // 先失焦提交（新版 Streamlit text_area 需 blur / Ctrl+Enter 才把值同步给后端），再点击开始推荐
    function commitAndStart(el) {
        el.blur();
        clickStart(0);
    }

    // 大输入框：Enter -> 开始推荐；Ctrl/Cmd+Enter -> 换行
    function onTextareaKeydown(e) {
        if (e.__autoApply) return;                       // 由脚本伪造的“应用”事件，交给 Streamlit 处理
        if (!isActive()) return;
        if (e.isComposing || e.keyCode === 229) return;  // 中文输入法候选选词时不触发
        if (e.key !== 'Enter') return;
        const el = e.currentTarget;
        if (e.ctrlKey || e.metaKey) {
            e.preventDefault(); e.stopPropagation();
            const start = el.selectionStart; const end = el.selectionEnd;
            const val = el.value;
            const newVal = val.substring(0, start) + '\\n' + val.substring(end);
            const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set;
            nativeSetter.call(el, newVal);
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.selectionStart = el.selectionEnd = start + 1;
        } else if (!e.shiftKey) {
            e.preventDefault(); e.stopPropagation();
            commitAndStart(el);
        }
    }

    // 忌口小输入框：Enter -> 开始推荐
    function onInputKeydown(e) {
        if (!isActive()) return;
        if (e.isComposing || e.keyCode === 229) return;  // 中文输入法候选选词时不触发
        if (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.metaKey) {
            e.preventDefault(); e.stopPropagation();
            commitAndStart(e.currentTarget);
        }
    }

    // 主输入框被清空后点击空白（失焦）时，把空值提交给 Streamlit，从而清空已推荐的菜
    function onTextareaBlur(e) {
        if (!isActive()) return;
        const el = e.currentTarget;
        if (el.value.trim()) return;  // 还有内容，不清空
        const hasResults = Array.from(doc.querySelectorAll('button'))
            .some(b => b.innerText && b.innerText.includes('查看详情') && b.checkVisibility());
        if (!hasResults) return;      // 当前没有推荐卡片，不用清空
        // 伪造 Ctrl+Enter（Streamlit 的“应用”快捷键），让后端收到空值触发清空逻辑
        const ev = new KeyboardEvent('keydown', {
            key: 'Enter', code: 'Enter', ctrlKey: true,
            bubbles: true, cancelable: true
        });
        ev.__autoApply = true;
        el.dispatchEvent(ev);
    }

    function bindAll() {
        window.parent.__enterStartToken = TOKEN;   // 抢占处理权
        const textarea = doc.querySelector('[data-testid="stTextAreaRootElement"] textarea')
            || Array.from(doc.querySelectorAll('textarea')).find(t => !t.closest('[data-testid="stChatInput"]'));
        const smallInput = doc.querySelector('input[placeholder*="忌口"]');

        const needTa = textarea && textarea.dataset[BIND] !== TOKEN;
        const needSmall = smallInput && smallInput.dataset[BIND] !== TOKEN;
        if (!needTa && !needSmall) return;

        // 重新绑定前先撤销本上下文的旧监听
        if (ctl) ctl.abort();
        ctl = new AbortController();
        const opts = { capture: true, signal: ctl.signal };

        if (textarea) {
            textarea.addEventListener('keydown', onTextareaKeydown, opts);
            textarea.addEventListener('blur', onTextareaBlur, opts);
            textarea.dataset[BIND] = TOKEN;
        }
        if (smallInput) {
            smallInput.addEventListener('keydown', onInputKeydown, opts);
            smallInput.dataset[BIND] = TOKEN;
        }
    }

    // 一次性关闭请求：确认选菜后自动点掉偶发残留的详情弹窗，全部消失后移除标记
    function closeRequestedDialog() {
        const req = doc.querySelector('#st-close-dialog-request');
        if (!req) return;
        const dlg = doc.querySelector('[data-testid="stDialog"]');
        if (!dlg) { req.remove(); return; }
        const btn = dlg.querySelector('button[aria-label="Close"]');
        if (btn && btn.isConnected) btn.click();
        const tries = (parseInt(req.dataset.tries || '0', 10) || 0) + 1;
        req.dataset.tries = tries;
        if (tries > 30) req.remove();   // 最多重试约 9 秒，避免标记永久残留
    }

    bindAll();
    closeRequestedDialog();
    setInterval(function () {
        bindAll();
        closeRequestedDialog();
    }, 300);
})();
</script>
"""
components.html(js_script, height=0, width=0)