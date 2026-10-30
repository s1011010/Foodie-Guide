"""本地规则：硬性过滤 + 打分。

只依赖标准库，不调用大模型，可以单独跑、单独测。
"""
from datetime import datetime

# 代码启动（导入本模块）时取一次当前时间，作为自动场景的依据
_START_TIME = datetime.now()


def get_time_scene(now=None):
    """按时间推断用餐场景：11:00-12:59 → 午餐，14:00-16:59 → 下午茶，其他时段返回 None。"""
    hour = (now or _START_TIME).hour
    if 11 <= hour < 13:
        return "午餐"
    if 14 <= hour < 17:
        return "下午茶"
    return None


def apply_time_scene(profile, now=None):
    """把时间推断出来的场景写进用户画像；不在上面两个时段则保持原样。"""
    scene = get_time_scene(now)
    if scene:
        profile["用餐场景"] = scene
    return profile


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


def score_food(food, profile):
    """天气/距离/场景打分，返回 (分数, 得分原因列表)。
    最后一个原因固定为"最终得分N分"，便于打印出该菜品的最终得分。"""
    apply_time_scene(profile)  # 先把时间推断的场景写进画像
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
    # 最后一条固定带上最终得分，方便直接打印/查看
    reasons.append(f"最终得分{score}分")
    return score, reasons
