"""本地规则：硬性过滤 + 打分。

只依赖标准库，不调用大模型，可以单独跑、单独测。
"""
import json
from datetime import datetime
from pathlib import Path

# 代码启动（导入本模块）时取一次当前时间，作为自动场景的依据
_START_TIME = datetime.now()

_HISTORY_PATH = Path(__file__).resolve().parent.parent / "history.json"


def _load_history_weights():
    """读取 history.json，返回 {菜品id: 权重} 字典；文件缺失/为空/损坏时返回空表。"""
    try:
        data = json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return data or {}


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


def hard_filter(foods, profile, user_forbid=None):
    """忌口命中剔除；预算不在区间剔除；口味无交集剔除；手动输入的忌口也一并剔除。
    若对应字段为 null 或空，跳过该条件。

    user_forbid: 用户手动输入的忌口列表（已按逗号切分、去空格），可选。
      匹配逻辑（任一命中即剔除）：
      - 用户词 精确出现在菜品的「含食材」里
      - 用户词 包含在 菜品的「忌口标签」里（如用户说"香菜"，菜品有"含香菜"）
      - 菜品的「忌口标签」包含 用户词（同上，双向覆盖）
    """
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
    # 手动忌口（空列表或 None 时跳过）
    user_forbid = user_forbid or []

    for food in foods:
        # ---- AI 提取的忌口 ----
        if taboos and (set(food["含食材"]) & set(taboos)):
            continue

        # ---- 用户手动输入的忌口（双保险）----
        if user_forbid:
            in_ings = set(food["含食材"])
            in_tags = set(food.get("忌口标签") or [])
            skip = False
            for forbid_word in user_forbid:
                # 1) 精确命中含食材
                if forbid_word in in_ings:
                    skip = True
                    break
                # 2) 用户词 被 忌口标签 包含（用户 "香菜" → 标签 "含香菜"）
                if any(forbid_word in t for t in in_tags):
                    skip = True
                    break
                # 3) 忌口标签 被 用户词 包含（用户 "含香菜" → 标签 "香菜"，较少见但防一手）
                if any(t in forbid_word for t in in_tags):
                    skip = True
                    break
            if skip:
                continue

        # ---- 预算 ----
        if budget and not (budget[0] <= food["价格"] <= budget[1]):
            continue
        # ---- 口味 ----
        if taste_pref and not (set(food["口味"]) & set(taste_pref)):
            continue
        result.append(food)
    return result


def score_food(food, profile, user_text=""):
    """多维度全量打分，返回 (分数, 得分原因列表)。

    覆盖5大类规则（场景与时间 / 距离与便捷 / 健康与特殊人群 / 口味与情绪 / 健康特色细分），
    叠加天气适配、历史偏好分。每命中一条即追加形如 "理由+N分" 的原因。
    user_text 为用户原话，与 AI 抽取的今日需求合并后用于关键词匹配。
    """
    apply_time_scene(profile)  # 先把时间推断的场景写进画像
    score = 0
    reasons = []

    # ---- 提取菜品字段 ----
    health_tags = food.get("健康标签") or []
    flavors = food.get("口味") or []
    level = food.get("距离等级") or ""
    walk_min = food.get("步行分钟", 99)
    suitable = food.get("适宜场景") or []
    spiciness = food.get("辣度") or ""
    category = food.get("品类") or ""
    suitable_people = food.get("适合人群") or []
    eat_methods = food.get("就餐方式") or []
    main_ingredients = food.get("主要食材") or []

    # ---- 提取画像字段 ----
    weather = profile.get("天气")
    scene = profile.get("用餐场景")
    need = str(profile.get("今日需求") or "")

    # 原话 + AI 抽取的今日需求，合并后统一做关键词匹配
    text = user_text + " " + need

    # ============================================================
    # 保留原有：天气适配（冷→热食 +20，热→凉食 +20）
    # ============================================================
    if weather == "冷" and food["温度"] == "热":
        score += 20
        reasons.append("热食暖身+20")
    if weather == "热" and food["温度"] == "凉":
        score += 20
        reasons.append("凉食解暑+20")

    # ============================================================
    # 1. 场景与时间（最高+20）
    #    用餐场景匹配（午餐/晚餐/夜宵/下午茶）：+10分
    # ============================================================
    if scene and scene in suitable:
        score += 10
        reasons.append(f"适合{scene}+10分")

    # ============================================================
    # 2. 距离与便捷（最高+15）
    #    - 距离等级为"近"（步行5分钟）：+10分
    #    - 就餐方式包含"外带/外卖"，且用户说了"赶时间/带走"：+5分
    #    （保留原有"中"距离 +5 作为兜底）
    # ============================================================
    if level == "近" or walk_min <= 5:
        score += 10
        reasons.append("距离很近+10分")
    elif level == "中" or walk_min <= 10:
        score += 5
        reasons.append("距离适中+5分")

    takeout_keywords = ("赶时间", "带走", "外带", "外卖", "打包")
    if any(m in ("外带", "外卖") for m in eat_methods) and \
       any(kw in text for kw in takeout_keywords):
        score += 5
        reasons.append("支持外带外卖+5分")

    # ============================================================
    # 3. 健康与特殊人群（最高+30）
    #    - 用户提到"减脂/低卡/减肥"，且菜品含"低脂/高蛋白"标签：+20分
    #    - 用户提到"清淡/解腻/上火/去火"，且菜品含"清淡/解腻/清热"标签：+15分
    #    - 用户身份匹配：菜品适合人群包含"学生党"或"上班族"：+5分
    # ============================================================
    fat_loss_kw = ("减脂", "低卡", "减肥")
    fat_loss_tags = ("低脂", "高蛋白")
    if any(kw in text for kw in fat_loss_kw) and \
       any(t in health_tags for t in fat_loss_tags):
        score += 20
        reasons.append("满足减脂需求+20分")

    calm_kw = ("清淡", "解腻", "上火", "去火", "降火")
    calm_tags = ("清淡", "解腻", "清热")
    if any(kw in text for kw in calm_kw) and \
       any(t in health_tags for t in calm_tags):
        score += 15
        reasons.append("满足清淡去火需求+15分")

    if any(p in suitable_people for p in ("学生党", "上班族")):
        score += 5
        reasons.append("学生上班族友好+5分")

    # ============================================================
    # 4. 口味与情绪（最高+30）
    #    - 用户提到"辣/重口"，且菜品辣度包含"中辣/重辣"：+20分
    #    - 用户提到"甜/甜品/奶茶"，且菜品口味含"甜" 或 品类含"甜品/饮品"：+20分
    #    - 用户提到"饿/顶饱/碳水"，且菜品品类为"主食"：+15分
    #    - 用户提到"鲜/好吃/美味"，且菜品口味含"鲜"：+10分
    # ============================================================
    if any(kw in text for kw in ("辣", "重口", "想吃辣")) and \
       ("中辣" in spiciness or "重辣" in spiciness):
        score += 20
        reasons.append("满足辣味需求+20分")

    sweet_kw = ("甜", "甜品", "奶茶", "甜点", "蛋糕")
    if any(kw in text for kw in sweet_kw) and \
       ("甜" in flavors or category in ("甜品", "饮品")):
        score += 20
        reasons.append("满足甜品需求+20分")

    if any(kw in text for kw in ("饿", "顶饱", "碳水", "管饱", "能吃饱")) and \
       category == "主食":
        score += 15
        reasons.append("碳水饱腹+15分")

    if any(kw in text for kw in ("鲜", "好吃", "美味", "香")) and \
       "鲜" in flavors:
        score += 10
        reasons.append("口味鲜美+10分")

    # ============================================================
    # 5. 健康特色细分（最高+20）
    #    - 健康标签包含"高蛋白"：+10分
    #    - 健康标签包含"易消化"或"养胃"：+10分
    # ============================================================
    if "高蛋白" in health_tags:
        score += 10
        reasons.append("高蛋白补充+10分")

    if any(t in health_tags for t in ("易消化", "养胃")):
        score += 10
        reasons.append("易消化养胃+10分")

    # ============================================================
    # 6. 主要食材强匹配（解决"想吃面食却给汤打高分"的业务漏洞）
    #    - 面/粉/米线/河粉关键词 + 主要食材含面条/面粉/意面/米线/河粉/米粉/红薯粉，
    #      或品类为"主食"：+30分
    #    - 肉/牛肉/鸡肉/猪肉/排骨 关键词 + 主要食材含对应肉类：+25分
    #    - 汤/喝汤 关键词 + 品类含"汤"：+25分
    #    - 菜/蔬菜/青菜 关键词 + 主要食材含青菜/生菜/西兰花/白菜：+15分
    # ============================================================
    # 面 / 粉 / 米线 匹配
    noodle_kw = ("面", "粉", "米线", "河粉", "面食", "面条")
    noodle_ingredients = ("面条", "面粉", "意面", "米线", "河粉", "米粉", "红薯粉", "苦荞面")
    if any(kw in user_text for kw in noodle_kw) and \
       (any(i in main_ingredients for i in noodle_ingredients) or category == "主食"):
        score += 30
        reasons.append("满足面食需求+30")

    # 肉类匹配：用户提到的肉关键词 → 主要食材里有对应肉
    meat_map = {
        "牛肉": ("牛肉",),
        "鸡肉": ("鸡肉", "鸡腿", "鸡"),
        "猪肉": ("猪肉",),
        "排骨": ("排骨",),
        "羊肉": ("羊肉",),
        "鸭肉": ("鸭肉",),
        "鱼": ("鱼片", "鱼排", "鱼丸", "鱼肉"),
        "肉": ("牛肉", "鸡肉", "猪肉", "排骨", "羊肉", "鸭肉"),
    }
    meat_hit = False
    for meat_kw, meat_ings in meat_map.items():
        if meat_kw in user_text and any(i in main_ingredients for i in meat_ings):
            meat_hit = True
            break
    if meat_hit:
        score += 25
        reasons.append("满足肉食需求+25")

    # 汤 / 喝汤 匹配（品类含"汤"才命中，避免名字带"汤"的非汤菜误加分）
    soup_kw = ("汤", "喝汤", "喝碗汤")
    if any(kw in user_text for kw in soup_kw) and "汤" in category:
        score += 25
        reasons.append("满足喝汤需求+25")

    # 蔬菜匹配
    veg_kw = ("青菜", "蔬菜", "生菜", "西兰花", "白菜", "吃素")
    veg_ingredients = ("青菜", "生菜", "西兰花", "白菜", "苦菊", "菠菜")
    if any(kw in user_text for kw in veg_kw) and \
       any(i in main_ingredients for i in veg_ingredients):
        score += 15
        reasons.append("满足蔬菜需求+15")

    # ============================================================
    # 保留原有：历史偏好分
    # ============================================================
    weights = _load_history_weights()
    weight = weights.get(food["id"], 0)
    if weight:
        score += weight
        reasons.append(f"符合您的历史偏好 +{weight}")

    # ---- 封顶：超过 100 强制压到 100 ----
    if score > 100:
        reasons.append("（分数已封顶至100分）")
        score = 100

    # 最后一条固定带上最终得分，方便直接打印/查看
    reasons.append(f"最终得分{score}分")
    return score, reasons
