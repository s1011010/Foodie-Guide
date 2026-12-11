"""本地规则：硬性过滤 + 打分。

只依赖标准库，不调用大模型，可以单独跑、单独测。
"""
import json
import re
from datetime import datetime
from pathlib import Path

# 代码启动（导入本模块）时取一次当前时间，作为自动场景的依据
_START_TIME = datetime.now()

_HISTORY_PATH = Path(__file__).resolve().parent.parent / "history.json"

# 品类口语同义词：用户说的词 → 菜品「品类大类」
_CATEGORY_ALIASES = {
    "菜肴": ("菜肴", "炒菜", "硬菜", "正餐"),
    "汤羹": ("汤羹", "汤类"),
}

# 模糊需求映射表：用户原话中的需求词 → 可用于匹配菜品的特征词。
# 匹配方式为「包含（in）」：特征词出现在菜品的 品类 / 品类大类 / 菜系 / 菜系大类
# （或名称）里即算命中，因此“快餐”能命中菜系“西式快餐”，“家常菜”能命中
# 品类“炒菜”和名称/食材里的“番茄、土豆”等家常菜。新增说法时直接加一行即可。
FUZZY_DEMAND_MAP = {
    "快餐": ("快餐", "汉堡", "炸鸡", "薯条", "披萨", "热狗", "三明治", "卷饼"),
    "家常菜": ("炒菜", "番茄", "西红柿", "土豆", "青椒", "茄子"),
    "家常": ("炒菜", "番茄", "西红柿", "土豆", "青椒", "茄子"),
    "日料": ("日式", "日韩料理", "寿司", "刺身", "味噌"),
    "日式": ("日式", "日韩料理", "寿司", "刺身", "味噌"),
    "韩料": ("韩式", "日韩料理", "泡菜", "石锅"),
    "韩式": ("韩式", "日韩料理", "泡菜", "石锅"),
    "汤": ("汤羹", "汤"),
    "喝汤": ("汤羹", "汤"),
    "火锅": ("火锅", "干锅"),
    "烧烤": ("烧烤", "烤串"),
    "甜点": ("甜品", "甜点", "蛋糕", "中式甜点", "西式甜点"),
    "甜品": ("甜品", "甜点", "蛋糕", "中式甜点", "西式甜点"),
    "奶茶": ("奶茶", "茶饮", "饮品"),
    "小吃": ("小吃", "街头小吃"),
    "西餐": ("西餐", "意式", "法式"),
    "轻食": ("沙拉", "轻食碗"),
}

# 模糊需求优先匹配的分类字段
_FUZZY_TEXT_FIELDS = ("品类", "品类大类", "菜系", "菜系大类")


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


# ---- 明确食材识别：用户点名某样食材时，只保留含该食材的菜 ----
_INGREDIENT_TRIGGER = re.compile(
    r"(?:想吃|想喝|想来|吃点|喝点|来点|来份|来碗|来一个|要份|要碗|要个|给我来|有没有)"
    r"(?:点|些|个|份|碗|一份|一碗|一点|一杯|一只)?"
    r"([^，,。.！!？?、；;：\s]{1,12})"
)

# 出现这些词说明是“不要/不想”，不算明确想吃
_NEGATIVE_WORDS = ("不吃", "不喝", "不要", "别", "没有", "忌", "免", "少放")


def _extract_target_ingredient(user_text, foods):
    """从用户原话里识别“明确点名的食材”。

    只在“想吃X / 来点X / 有没有X”这类诉求片段里找，且片段必须命中菜品库里
    真实出现过的食材名（数据驱动，避免把“清淡”“便宜”当成食材）。
    找不到明确食材时返回 None。
    """
    if not user_text:
        return None
    vocab = set()
    for food in foods:
        for key in ("含食材", "主要食材"):
            for ing in food.get(key) or []:
                if ing:
                    vocab.add(ing)
    if not vocab:
        return None

    for match in _INGREDIENT_TRIGGER.finditer(user_text):
        segment = match.group(1)
        # 否定语境：不想吃 / 不要 / 别来，跳过
        if any(word in segment for word in _NEGATIVE_WORDS):
            continue
        if user_text[max(0, match.start() - 1):match.start()] in ("不", "别", "没"):
            continue
        hits = [ing for ing in vocab if ing in segment]
        if hits:
            return max(hits, key=len)
    return None


def _food_has_ingredient(food, target):
    """菜品是否真的含有该食材（只看含食材 / 主要食材，不做模糊联想）。"""
    ingredients = set(food.get("含食材") or []) | set(food.get("主要食材") or [])
    return target in ingredients


# ---- 明确菜系识别：用户点名某个菜系时，只保留该菜系的菜 ----
def _cuisine_negated(user_text, index):
    """菜系词前面出现否定词（不想吃川菜）时，不算明确想吃该菜系。"""
    prefix = user_text[max(0, index - 3):index]
    return any(word in prefix for word in ("不", "别", "忌", "没", "免"))


def _extract_target_cuisine(user_text, foods):
    """从用户原话里识别“明确点名的菜系”，返回菜系名；没有则返回 None。

    以菜品库里真实存在的菜系为词表，兼容三种说法：
      1) 菜系名原样出现：川渝 / 中式家常
      2) 用户多说了“菜”字：菜系“东北” ← 用户说“东北菜”
      3) 菜系自带“菜”字：菜系“广西菜” ← 用户说“广西”
    """
    if not user_text:
        return None
    vocab = {food.get("菜系") for food in foods if food.get("菜系")}
    if not vocab:
        return None

    best = None
    for cuisine in vocab:
        core = cuisine[:-1] if cuisine.endswith("菜") and len(cuisine) > 2 else cuisine
        for token in {cuisine, core, core + "菜"}:
            if not token:
                continue
            start = user_text.find(token)
            if start == -1:
                continue
            if _cuisine_negated(user_text, start):
                continue
            if best is None or len(token) > len(best[1]):
                best = (cuisine, token)
            break
    return best[0] if best else None


# ---- 模糊需求识别：用户说“快餐 / 家常菜 / 日料 / 喝汤”这类归类型说法 ----
def _fuzzy_demand_hits(user_text):
    """返回原话中命中的模糊需求词（FUZZY_DEMAND_MAP 的 key），长的优先。

    与明确菜系一样，命中位置前有否定词（不想吃快餐）时不算。
    """
    if not user_text:
        return []
    hits = []
    for key in FUZZY_DEMAND_MAP:
        start = user_text.find(key)
        while start != -1:
            if not _cuisine_negated(user_text, start):
                hits.append(key)
                break
            start = user_text.find(key, start + 1)
    return sorted(hits, key=len, reverse=True)


def _food_matches_fuzzy_demand(food, demand_key):
    """菜品是否命中某个模糊需求词（包含关系，不做等于比较）。

    特征词只要出现在 品类 / 品类大类 / 菜系 / 菜系大类的任意字段里即算命中；
    长度 ≥2 的特征词还允许匹配菜品名称（如“汉堡”“炸鸡”），
    单字特征词（如“汤”）不匹配名称，避免“酸梅汤 / 灌汤包”被误判。
    """
    tokens = FUZZY_DEMAND_MAP.get(demand_key) or ()
    fields = [str(food.get(k) or "") for k in _FUZZY_TEXT_FIELDS]
    name = str(food.get("名称") or "")
    for token in tokens:
        if not token:
            continue
        if any(token in value for value in fields):
            return True
        if len(token) >= 2 and token in name:
            return True
    return False


def hard_filter(foods, profile, user_text="", user_forbid=None):
    """明确食材 / 明确菜系优先 → 忌口 → 手动忌口 → 预算 → 口味，逐条剔除。
    若对应字段为 null 或空，跳过该条件。

    user_text: 用户原话，用于识别“明确点名的食材 / 菜系 / 模糊需求”，可选。
      识别到食材（如“想吃蜘蛛”）→ 只保留含该食材的菜；
      识别到菜系（如“想吃东北菜”）→ 只保留该菜系的菜；
      识别到模糊需求（如“想吃快餐 / 家常菜 / 日料 / 喝汤”）→ 按
      FUZZY_DEMAND_MAP 做包含匹配，只保留命中该类型的菜。

    user_forbid: 用户手动输入的忌口列表（已按逗号切分、去空格），可选。
      匹配逻辑（任一命中即剔除）：
      - 用户词 精确出现在菜品的「含食材」里
      - 用户词 包含在 菜品的「忌口标签」里（如用户说"香菜"，菜品有"含香菜"）
      - 菜品的「忌口标签」包含 用户词（同上，双向覆盖）
    """
    # 先针对用户原话提取模糊需求（快餐 / 家常菜 / 日料 / 喝汤…），与 profile 无关
    demand_hits = _fuzzy_demand_hits(user_text)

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

    # 明确食材 / 明确菜系
    target_ingredient = _extract_target_ingredient(user_text, foods)
    target_cuisine = _extract_target_cuisine(user_text, foods)

    result = []
    for food in foods:
        # ---- 明确食材优先 ----
        if target_ingredient and not _food_has_ingredient(food, target_ingredient):
            continue

        # ---- 明确菜系优先 ----
        if target_cuisine and food.get("菜系") != target_cuisine:
            continue

        # ---- 模糊需求：针对 user_text 匹配，没命中直接剔除（不降级凑数）----
        if demand_hits and not any(
            _food_matches_fuzzy_demand(food, key) for key in demand_hits
        ):
            continue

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

    覆盖4大类规则（场景与时间 / 健康与特殊人群 / 口味与情绪 / 健康特色细分），
    叠加天气适配、历史偏好分。每命中一条即追加形如 "理由+N分" 的原因。
    user_text 为用户原话，与 AI 抽取的今日需求合并后用于关键词匹配。
    """
    apply_time_scene(profile)  # 先把时间推断的场景写进画像
    score = 0
    reasons = []

    # ---- 提取菜品字段 ----
    health_tags = food.get("健康标签") or []
    flavors = food.get("口味") or []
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
    # 2. 便捷（最高+5）
    #    - 就餐方式包含"外带/外卖"，且用户说了"赶时间/带走"：+5分
    #    （已去掉距离加分：菜品库没有距离/步行分钟字段）
    # ============================================================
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
    # 7. 菜系强匹配（用户原话直接子串包含 → +50，打破 AI 提取偏差）
    #    双向匹配：菜品菜系名 出现在 user_text 里，或 菜系名每个字都在 user_text 里
    # ============================================================
    cuisine = food.get("菜系", "")
    if cuisine:
        if cuisine in user_text:
            score += 50
            reasons.append(f"满足{cuisine}菜系需求+50分")
        else:
            # 模糊：用户说"川菜" vs 菜系"川渝" → 菜系两字都在 user_text 里
            c_chars = [c for c in cuisine if c.strip()]
            if len(c_chars) >= 2 and all(c in user_text for c in c_chars):
                score += 50
                reasons.append(f"满足{cuisine}菜系需求+50分")

    # ============================================================
    # 8. 品类强匹配（用户原话直接子串包含 → +50，打破 AI 提取偏差）
    #    细分品类名（如"甜品"）直接命中；
    #    口语词（炒菜/硬菜/正餐/汤类）按品类大类映射后命中
    # ============================================================
    big_category = food.get("品类大类") or ""
    if category and category in user_text:
        score += 50
        reasons.append(f"满足{category}品类需求+50分")
    elif big_category and any(
        word in user_text for word in _CATEGORY_ALIASES.get(big_category, ())
    ):
        score += 50
        reasons.append(f"满足{big_category}品类需求+50分")

    # ============================================================
    # 9. 模糊需求强匹配（快餐 / 家常菜 / 日料 / 喝汤 等 → +50）
    #    与硬过滤共用 FUZZY_DEMAND_MAP，只加一次，取最具体的命中词
    #    user_text 必须是用户原话（调用方传入），不能换成 AI 抽取的画像字段
    # ============================================================
    for demand_key in _fuzzy_demand_hits(user_text):
        if _food_matches_fuzzy_demand(food, demand_key):
            score += 50
            reasons.append(f"满足{demand_key}需求+50分")
            break

    # ============================================================
    # 10. 精准食材强匹配（用户原话直接子串包含 → +60，打破 AI 提取偏差）
    #    命中 菜品主要食材 的任意一项即加分，只加一次不叠加
    # ============================================================
    precise_ings = food.get("主要食材", []) or []
    for ing in precise_ings:
        if ing and ing in user_text:
            score += 60
            reasons.append(f"食材「{ing}」精确匹配+60分")
            break

    # ============================================================
    # 保留原有：历史偏好分
    # ============================================================
    weights = _load_history_weights()
    weight = weights.get(food["id"], 0)
    if weight:
        score += weight
        reasons.append(f"符合您的历史偏好 +{weight}")

    # 最后一条固定带上最终得分，方便直接打印/查看
    reasons.append(f"最终得分{score}分")
    return score, reasons
