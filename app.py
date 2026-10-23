"""校园美食推荐助手 Demo

只问用户一句"今天怎么样？"，AI 从自然语言中抽取饮食画像，
再走 硬性过滤 → 规则打分 Top5 → AI 精选 3 个。
只用标准库 + openai + python-dotenv。
"""
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

# ======================== 配置开关 ========================
VERBOSE = False  # True 时打印 [1][2][3][4] 中间过程；False 时只输出最终推荐
# =========================================================

# 读取同目录 .env；已有环境变量优先
load_dotenv(Path(__file__).with_name(".env"), override=False)

# 启动时只校验配置
required = ("COURSE_API_KEY", "COURSE_BASE_URL", "COURSE_MODEL")
missing = [k for k in required if not os.environ.get(k, "").strip()]
if missing:
    raise SystemExit("缺少配置：" + "、".join(missing) + "，请先配置 .env")

client = OpenAI(
    api_key=os.environ["COURSE_API_KEY"],
    base_url=os.environ["COURSE_BASE_URL"],
    timeout=30.0,
    max_retries=0,
)
MODEL = os.environ["COURSE_MODEL"]


def vprint(*args, **kwargs):
    """VERBOSE=True 时才打印的调试函数"""
    if VERBOSE:
        print(*args, **kwargs)


def load_foods():
    """读取菜品库"""
    path = Path(__file__).with_name("foods.json")
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------- 第1步：AI 抽取饮食画像 ----------------
def extract_profile(user_text):
    """把用户一句话发给 AI，抽取成结构化 JSON 画像。
    返回 dict 或 None（解析失败时）。"""
    system_prompt = (
        "你是校园美食推荐助手的信息抽取模块。\n"
        "——如果用户输入明显与饮食无关、恶意、极端或不当内容（如吃人、毒药、"
        "暴力、违法等），直接返回 JSON：{\"恶意\": true}\n"
        "——如果是正常饮食相关询问，抽取饮食画像，字段：口味偏好[]、忌口[]、"
        "预算区间[lo,hi]、距离容忍、今日需求、用餐场景、天气。没提到的字段填 null 或空数组。\n"
        "口味偏好只能从这些值里选：辣、咸、酸、甜、鲜、清淡、香、麻。"
        "其他描述（如热乎、少油）放今日需求，不要放口味偏好。\n"
        "用餐场景只能从这些值里选：早餐、午餐、晚餐、夜宵。"
        "天气只能填 冷 或 热，没提到填 null。\n"
        "预算区间必须是两个整数 [lo,hi]，不能出现 null。"
        "若用户只说上限，下限填 0；只说下限，上限填 9999；完全没提填 null。\n"
        "只输出 JSON，不要解释。"
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_text},
    ]
    try:
        resp = client.chat.completions.create(
            model=MODEL, messages=messages, temperature=0.1,
        )
        text = resp.choices[0].message.content.strip()
        # 容错：截取第一个 { 到最后一个 }，防 markdown 代码块
        text = text[text.index("{"): text.rindex("}") + 1]
        profile = json.loads(text)
        # 恶意 / 无关输入 → 视为抽取失败，让上层重新提问
        if isinstance(profile, dict) and profile.get("恶意") is True:
            vprint("  [AI 抽取] 检测到恶意/无关输入")
            return None
        return profile
    except Exception as e:
        vprint(f"  [AI 抽取] 失败：{e}")
        return None


# ---------------- 第2步：硬性过滤（纯规则） ----------------
def hard_filter(foods, profile):
    """忌口命中剔除；预算不在区间剔除；口味无交集剔除。
    若对应字段为 null 或空，跳过该条件。"""
    result = []
    # 忌口可能为 null
    taboos = profile.get("忌口") or []
    # 预算可能为 null；AI 偶尔会把单边写成 [null, 14]，这里归一
    budget = profile.get("预算区间")
    if budget:
        lo, hi = budget[0], budget[1]
        lo = 0 if lo is None else lo      # 下限缺失 → 不设下限
        hi = 9999 if hi is None else hi   # 上限缺失 → 不设上限
        budget = [lo, hi]
    # 口味偏好可能为 null 或空
    taste_pref = profile.get("口味偏好") or []

    for food in foods:
        # 忌口：菜品含食材与忌口有交集 → 剔除
        if taboos and (set(food["含食材"]) & set(taboos)):
            continue
        # 预算：价格不在区间 → 剔除（budget 为 null 时跳过）
        if budget and not (budget[0] <= food["价格"] <= budget[1]):
            continue
        # 口味：有偏好但无交集 → 剔除（taste_pref 为空时跳过）
        if taste_pref and not (set(food["口味"]) & set(taste_pref)):
            continue
        result.append(food)
    return result


# ---------------- 第3步：规则打分（纯规则） ----------------
def score_food(food, profile):
    """天气/距离/场景打分，返回 (分数, 得分原因列表)"""
    score = 0
    reasons = []
    weather = profile.get("天气")
    # 天冷 + 热食 → +20
    if weather == "冷" and food["温度"] == "热":
        score += 20
        reasons.append("热食暖身+20")
    # 天热 + 凉食 → +20
    if weather == "热" and food["温度"] == "凉":
        score += 20
        reasons.append("凉食解暑+20")
    # 距离近 → +10
    if food["距离"] == "步行5分钟":
        score += 10
        reasons.append("距离近+10")
    # 场景匹配 → +10（用餐场景 为 null 时跳过）
    scene = profile.get("用餐场景")
    if scene and scene in food["适宜场景"]:
        score += 10
        reasons.append(f"适合{scene}+10")
    return score, reasons


# ---------------- 第4步：AI 精选 3 个 ----------------
def ai_pick(top5, profile, user_text):
    """把 Top5 + 画像 + 用户原话 发给 AI，挑 3 个并给一句话理由。
    返回 [(food, 理由)] 列表；失败返回空列表。"""
    candidates = [
        {"id": f["id"], "名称": f["名称"], "价格": f["价格"], "口味": f["口味"],
         "温度": f["温度"], "油腻度": f["油腻度"], "距离": f["距离"]}
        for f in top5
    ]
    user_content = json.dumps(
        {"用户原话": user_text, "饮食画像": profile, "候选菜品": candidates},
        ensure_ascii=False,
    )
    messages = [
        {"role": "system", "content": (
            "你是校园美食推荐助手。根据用户的饮食画像、今日需求和天气，"
            "从候选菜品中挑最合适的 3 个，每个给一句话理由。"
            "理由不超过15个字，简洁有重点。"
            "只输出 JSON 数组，不要多余解释，格式：[{\"id\":\"...\",\"理由\":\"...\"}]"
        )},
        {"role": "user", "content": user_content},
    ]
    try:
        resp = client.chat.completions.create(
            model=MODEL, messages=messages, temperature=0.3,
        )
        text = resp.choices[0].message.content.strip()
        text = text[text.index("["): text.rindex("]") + 1]
        picks = json.loads(text)
        by_id = {f["id"]: f for f in top5}
        result = []
        for p in picks:
            fid = p["id"]
            if fid in by_id:  # 只接受 Top5 里的 id，防幻觉
                # 理由截断到15字，防 AI 不听话
                reason = p["理由"][:15]
                result.append((by_id[fid], reason))
        return result
    except Exception as e:
        vprint(f"  [AI 精选] 失败：{e}")
        return []


# ---------------- 推荐主流程 ----------------
def recommend(user_text, foods, excluded_ids=None):
    excluded_ids = excluded_ids or set()
    available_foods = [f for f in foods if f["id"] not in excluded_ids]
    if not available_foods:
        print("所有菜品都已经推荐过了，实在没得推荐啦~")
        return True, []

    # --- 第1步：AI 抽取画像 ---
    vprint("[1] AI 抽取饮食画像…")
    profile = extract_profile(user_text)
    if not profile:
        print("没太听懂，能再说一遍吗？")
        return False, []
    vprint(f"    画像：{json.dumps(profile, ensure_ascii=False)}")

    # --- 第2步：硬性过滤 ---
    filtered = hard_filter(available_foods, profile)
    names = "、".join(f["名称"] for f in filtered) or "无"
    vprint(f"[2] 硬性过滤后剩 {len(filtered)} 个（{names}）")
    if not filtered:
        print("没有符合条件的菜品，换个说法试试吧。")
        return True, []

    # --- 第3步：规则打分 Top5 ---
    scored = [(f, *score_food(f, profile)) for f in filtered]
    scored.sort(key=lambda x: x[1], reverse=True)
    top5 = scored[:5]
    vprint("[3] 规则打分 Top5：")
    for food, score, reasons in top5:
        vprint(f"    {food['名称']}（{food['价格']}元）{score}分 ← {'，'.join(reasons) or '无加分'}")

    # --- 第4步：AI 精选 3 个 ---
    vprint("[4] 调用 AI 精选…")
    picks = ai_pick([f for f, _, _ in top5], profile, user_text)
    if not picks:  # AI 失败 → 降级取规则 Top3
        vprint("    AI 精选失败，降级为规则 Top3")
        picks = [(f, "；".join(rs) or "符合口味和预算") for f, _, rs in top5[:3]]

    # --- 最终输出（极简模式）---
    print("\n🍽️ 今日推荐")
    for i, (food, reason) in enumerate(picks[:3], 1):
        print(f"  {i}. {food['名称']}（¥{food['价格']}）— {reason}")
    print()
    return True, picks[:3]


def main():
    foods = load_foods()
    excluded_ids = set()
    question = "今天怎么样？"

    while True:
        print("=" * 30)
        user_text = input(f"{question}\n> ").strip()
        if not user_text:
            continue

        ok, picks = recommend(user_text, foods, excluded_ids)
        if not ok:
            continue  # 抽取失败，重新问同一个问题

        if not picks:
            break  # 没有可推荐的了，结束

        # 把本次推荐的三个排除，下一轮不再出现
        for food, _ in picks:
            excluded_ids.add(food["id"])

        # 询问用户是否满意
        ans = input("\n想好吃啥了吗？\n> ").strip()
        neg_keywords = ["不", "没", "否", "换", "算了"]
        if any(k in ans for k in neg_keywords):
            question = "想吃点什么？"
            continue  # 不满意，再来一轮
        break  # 满意（或空回答），结束


if __name__ == "__main__":
    main()
