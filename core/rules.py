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
# 特征词可匹配品类、菜系、口味、辣度、健康标签、食材及菜品名称；
# 单字口味还会匹配对应口味字段，避免“甜”“辣”只命中分类而没有命中口味。
FUZZY_DEMAND_MAP = {
    "酸": ("酸", "酸味", "酸辣", "酸菜", "醋"),
    "甜": ("甜", "甜品", "甜点", "蛋糕", "奶茶"),
    "苦": ("苦", "苦瓜", "苦菊", "苦荞", "清热"),
    "辣": ("辣", "中辣", "重辣", "川菜", "湘菜", "火锅"),
    "咸": ("咸", "咸鲜", "卤", "酱香"),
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

# 口语需求 → 菜品健康标签 / 口味 / 辣度 / 品类中的标准词；斜杠表示任一命中。
COLLOQUIAL_MAP = {
    "少油少盐": "清淡",
    "去油": "清淡",
    "解腻": "清淡/酸",
    "重口": "重辣/麻",
    "没胃口": "酸/辣",
    "顶饱": "主食",
    "大口吃肉": "高蛋白",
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
# 泛称食材：用户只说“肉 / 菜 / 蔬菜”这类大类时走宽匹配。
# 必须分类管理：泛肉词只匹配肉类/海鲜，泛菜词只匹配蔬菜/素食，理由也分开写。
GENERIC_MEAT_WORDS = {"肉", "肉类", "荤菜", "肉食", "海鲜"}
GENERIC_VEG_WORDS = {"菜", "蔬菜", "青菜", "素菜", "吃素"}
GENERIC_MEAT_VEG = GENERIC_MEAT_WORDS | GENERIC_VEG_WORDS

# 肉类/海鲜食材特征字
# 肉类 / 海鲜 / 荤食关键词：含任一项即视为荤菜，泛蔬菜需求绝不放行
MEAT_SEA = (
    "鸡肉", "鸡腿", "鸡翅", "鸡胸", "鸡丝", "猪肉", "排骨", "牛肉", "肥牛",
    "羊肉", "鸭肉", "鱼", "鱼片", "鱼排", "鱼丸", "虾", "虾仁", "海鲜", "蟹",
    "鱿鱼", "花甲", "肥肠", "火腿", "培根", "叉烧", "肉末", "肉丸", "肉松",
    "内脏", "鸭血",
)

# 蔬菜/素食食材特征字
_VEG_HINTS = (
    "菜", "番茄", "西红柿", "土豆", "茄子", "青椒", "黄瓜", "苦瓜", "豆芽",
    "菌菇", "蘑菇", "香菇", "金针菇", "木耳", "豆腐", "萝卜", "芹菜", "莲藕",
    "冬瓜", "南瓜", "山药", "秋葵", "海带", "玉米", "豌豆", "豆角", "毛豆",
    "韭菜", "洋葱", "莴笋", "芦笋", "苦菊",
)

# 菜名里出现这些字，说明本身就是蔬菜/素菜（沙拉 / 豆腐 / 菌菇 / 凉菜…）
_VEG_NAME_HINTS = (
    "菜", "蔬", "沙拉", "素", "豆腐", "菌", "菇", "笋", "茄", "瓜", "豆",
    "藕", "萝卜", "番茄", "土豆", "黄瓜",
)

_INGREDIENT_TRIGGER = re.compile(
    r"(?:想吃|想喝|想来|吃点|喝点|来点|来份|来碗|来一个|要份|要碗|要个|给我来|有没有)"
    r"(?:点|些|个|份|碗|一份|一碗|一点|一杯|一只)?"
    r"([^，,。.！!？?、；;：\s]{1,12})"
)

# 出现这些词说明是“不要/不想”，不算明确想吃
_NEGATIVE_WORDS = ("不吃", "不喝", "不要", "别", "没有", "忌", "免", "少放")

# 搭配语境：出现这些词时，原话里的食物只是搭配对象，不做食材硬过滤
_PAIR_CONTEXT_WORDS = ("配个", "配点", "配份", "搭个", "搭点", "喝的", "饮料", "搭配")

# 裸输入（不带“想吃”等动词）直查食材时，允许的最长字数
_BARE_MAX_LEN = 8


def _compact_text(user_text):
    """去掉标点和空白，只保留文字/数字，便于裸输入直查。"""
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", user_text or "")


def _trigger_segments(user_text):
    """产出“想吃X / 来点X / 有没有X”里被点名的诉求片段（已剔除否定语境）。"""
    if not user_text:
        return
    for match in _INGREDIENT_TRIGGER.finditer(user_text):
        segment = match.group(1)
        # 否定语境：不想吃 / 不要 / 别来，跳过
        if any(word in segment for word in _NEGATIVE_WORDS):
            continue
        if user_text[max(0, match.start() - 1):match.start()] in ("不", "别", "没"):
            continue
        yield segment


def _match_bare_ingredient(user_text, vocab):
    """裸食材直查兜底：用户只输入“驴肉”“肉”“白菜”这类短语时也能识别。

    限制条件（避免把长句、搭配语境误当食材需求）：
      - 不含“配个 / 喝的 / 饮料 / 搭配”等搭配语境；
      - 去标点空白后不超过 8 字；
      - 否定语境（不吃驴肉）直接跳过。
    专词要求 ≥2 字（避免“有点油”命中单字食材“油”），整句等于单字泛词/食材时除外。
    """
    compact = _compact_text(user_text)
    if not compact or len(compact) > _BARE_MAX_LEN:
        return None
    if any(word in compact for word in _PAIR_CONTEXT_WORDS):
        return None
    if any(word in compact for word in _NEGATIVE_WORDS):
        return None

    hits = [
        ing for ing in vocab
        if ing in compact and (len(ing) >= 2 or ing == compact)
    ]
    if compact in GENERIC_MEAT_VEG:
        hits.append(compact)
    return max(hits, key=len) if hits else None


def _extract_target_ingredient(user_text, foods):
    """从用户原话里识别“明确点名的食材”。

    先按“想吃X / 来点X / 有没有X”这类诉求片段找：
      - 专词：片段命中菜品库里真实出现过的食材名（数据驱动，避免把“清淡”“便宜”当成食材）；
      - 泛词：片段本身就是“肉 / 菜 / 海鲜”这类泛称（见 GENERIC_MEAT_VEG）。
    正则没命中时，再走“裸食材直查”兜底（如只输入“驴肉”“肉”）。
    专词优先于泛词；找不到明确食材时返回 None。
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

    for segment in _trigger_segments(user_text):
        hits = [ing for ing in vocab if ing in segment]
        if hits:
            return max(hits, key=len)
        # 泛称：片段就是泛词本身（“想吃肉”“来点菜”），不含其他修饰
        if segment in GENERIC_MEAT_VEG:
            return segment
    return _match_bare_ingredient(user_text, vocab)


def _generic_demand(user_text):
    """用户原话里是否点名了泛称食材（肉 / 蔬菜 …），返回该泛词或 None。"""
    for segment in _trigger_segments(user_text):
        if segment in GENERIC_MEAT_VEG:
            return segment
    # 裸输入“肉”“菜”：没有动词也算泛词需求
    compact = _compact_text(user_text)
    if compact in GENERIC_MEAT_VEG and not any(
        word in compact for word in _PAIR_CONTEXT_WORDS + _NEGATIVE_WORDS
    ):
        return compact
    return None


def _food_has_ingredient(food, target):
    """菜品是否真的含有该食材（只看含食材 / 主要食材，不做模糊联想）。"""
    ingredients = set(food.get("含食材") or []) | set(food.get("主要食材") or [])
    return target in ingredients


def _food_ingredients(food):
    return list(food.get("含食材") or []) + list(food.get("主要食材") or [])


def _ingredient_is_meat(ingredient):
    return any(keyword in ingredient for keyword in MEAT_SEA)


def _food_contains_meat(food):
    """含肉 / 海鲜类食材即命中（主食里带肉丝也算荤）。"""
    return any(_ingredient_is_meat(ing) for ing in _food_ingredients(food))


def _food_is_veg(food):
    """严格判定“真正的蔬菜 / 素食菜”。

    先剔除：主要食材含 MEAT_SEA（配菜有青菜也不算素菜）。
    再满足任一即通过：
      a) 健康标签含“素食”
      b) 适合人群含“素食者”
      c) 名称含蔬菜类字眼（沙拉 / 豆腐 / 菌菇 / 凉菜…）
      d) 主要食材含蔬菜类
    """
    main_ingredients = food.get("主要食材") or []
    if any(_ingredient_is_meat(ing) for ing in main_ingredients):
        return False
    if "素食" in (food.get("健康标签") or []):
        return True
    if "素食者" in (food.get("适合人群") or []):
        return True
    name = str(food.get("名称") or "")
    if any(hint in name for hint in _VEG_NAME_HINTS):
        return True
    return any(hint in ing for ing in main_ingredients for hint in _VEG_HINTS)


def _food_matches_generic(food, generic):
    """泛词按类别分派匹配：泛肉词查肉食，泛菜词查蔬菜，互不串门。"""
    if generic in GENERIC_MEAT_WORDS:
        return _food_contains_meat(food)
    if generic in GENERIC_VEG_WORDS:
        return _food_is_veg(food)
    return False


def _term_negated(user_text, term):
    """原话里该食材词是否只出现在否定语境中（不吃驴肉 / 别点白菜）。"""
    start = user_text.find(term)
    while start != -1:
        prefix = user_text[max(0, start - 2):start]
        if not any(word in prefix for word in ("不", "别", "没", "忌", "免")):
            return False
        start = user_text.find(term, start + 1)
    return True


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

    酸、甜、苦、辣、咸按去空格后的原话强制命中；其他词仍排除否定语境。
    """
    if not user_text:
        return []
    compact_text = re.sub(r"\s+", "", user_text)
    hits = [key for key in ("酸", "甜", "苦", "辣", "咸") if key in compact_text]
    for key in FUZZY_DEMAND_MAP:
        if key in hits:
            continue
        start = user_text.find(key)
        while start != -1:
            if not _cuisine_negated(user_text, start):
                hits.append(key)
                break
            start = user_text.find(key, start + 1)
    return sorted(hits, key=len, reverse=True)


def _food_matches_fuzzy_demand(food, demand_key):
    """菜品是否命中某个模糊需求词（包含关系，不做等于比较）。

    分类和菜系字段使用包含匹配；口味、健康标签、辣度使用精确匹配；
    食材允许包含匹配，长度 ≥2 的特征词还允许匹配菜品名称。
    """
    tokens = FUZZY_DEMAND_MAP.get(demand_key) or ()
    fields = [str(food.get(k) or "") for k in _FUZZY_TEXT_FIELDS]
    exact_tags = set(food.get("口味") or []) | set(food.get("健康标签") or [])
    spiciness = str(food.get("辣度") or "")
    ingredients = [
        str(item)
        for key in ("含食材", "主要食材")
        for item in (food.get(key) or [])
    ]
    name = str(food.get("名称") or "")
    for token in tokens:
        if not token:
            continue
        if any(token in value for value in fields):
            return True
        if token in exact_tags or token == spiciness:
            return True
        if any(token in ingredient for ingredient in ingredients):
            return True
        if len(token) >= 2 and token in name:
            return True
    return False


def hard_filter(foods, profile, user_text="", user_forbid=None):
    """明确食材 / 明确菜系优先 → 忌口 → 手动忌口 → 预算 → 口味，逐条剔除。
    若对应字段为 null 或空，跳过该条件。

    user_text: 用户原话，用于识别“明确点名的食材 / 菜系 / 模糊需求”，可选。
      识别到食材（如“想吃蜘蛛”）→ 只保留含该食材的菜（泛词宽匹配、专词严匹配，
      无命中即返回空列表，不做降级）；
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

    # 搭配意图：用户说“配个喝的 / 配个饮料 / 配个汤 / 配个小吃”时，
    # 原话里的主体食物（如泡面）只是搭配对象，不能当成本次要吃的东西
    pair_need = profile.get("需搭配") is True
    pair_target = str(profile.get("今日需求") or "")
    if pair_target not in ("饮品", "小吃"):
        pair_target = None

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
    # 双轨制：泛词（肉 / 菜 / 海鲜…）宽匹配，专词（驴肉 / 白菜…）严匹配
    is_generic = target_ingredient in GENERIC_MEAT_VEG
    target_cuisine = _extract_target_cuisine(user_text, foods)

    result = []
    for food in foods:
        # ---- 搭配意图：只保留饮品 / 小吃，主体食物的强过滤全部跳过 ----
        if pair_need:
            big_category = food.get("品类大类") or ""
            if pair_target:
                if pair_target not in big_category:
                    continue
            elif not any(cat in big_category for cat in ("饮品", "小吃")):
                continue

        # ---- 模糊需求一票否决（放在最前面，不匹配直接滚蛋）----
        if demand_hits and not pair_need:
            # 如果用户提了模糊需求，只要这个菜不匹配任意一个需求，直接滚蛋！
            if not any(_food_matches_fuzzy_demand(food, key) for key in demand_hits):
                continue

        # ---- 明确食材优先（搭配语境下跳过，避免“给泡面配个喝的”只留泡面）----
        # 泛词：按类别宽匹配（肉 → 肉食，蔬菜 → 蔬菜/素食）
        # 专词：必须精确命中该食材，绝不降级、不用近似菜凑数
        if not pair_need and target_ingredient:
            if is_generic:
                if not _food_matches_generic(food, target_ingredient):
                    continue
            elif not _food_has_ingredient(food, target_ingredient):
                continue

        # ---- 明确菜系优先（搭配语境下同样跳过）----
        if not pair_need and target_cuisine and food.get("菜系") != target_cuisine:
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
        # “清淡”在菜品库中属于健康标签，需与口味字段一起参与偏好匹配。
        food_tastes = set(food.get("口味") or [])
        if "清淡" in (food.get("健康标签") or []):
            food_tastes.add("清淡")
        if taste_pref and not (food_tastes & set(taste_pref)):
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

    # ---- 0. 模糊需求强加分（直接针对 user_text 原话，与 profile 无关）----
    demand_hits = _fuzzy_demand_hits(user_text)
    if demand_hits:
        for key in demand_hits:
            if _food_matches_fuzzy_demand(food, key):
                score += 50
                reasons.append(f"满足{key}需求+50分")
                break

    # ---- 0.1 搭配意图：要“配个喝的”时饮品直接强加分 ----
    if profile.get("需搭配") is True and "饮品" in (food.get("品类大类") or ""):
        score += 60
        reasons.append("搭配饮品需求+60分")

    # ---- 0.2 泛称食材宽匹配（泛肉词只吃肉食理由，泛菜词只吃蔬菜理由）----
    generic_demand = _generic_demand(user_text)
    if generic_demand and _food_matches_generic(food, generic_demand):
        score += 40
        if generic_demand in GENERIC_MEAT_WORDS:
            reasons.append("满足泛肉食需求+40分")
        else:
            reasons.append("满足蔬菜需求+40分")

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

    # ---- AI 健康意图：糖、脂限制只做双向打分，不再从原话猜测 ----
    if profile.get("限制_糖") is True:
        # 用户明确表达“甜”的正向需求时，不再惩罚高糖菜品。
        if "高糖" in health_tags and "甜" not in demand_hits:
            score -= 50
            reasons.append("高糖警告-50")
        if any(tag in health_tags for tag in ("低脂", "清淡")):
            score += 30
            reasons.append("低脂/清淡，符合低糖需求+30")

    if profile.get("限制_脂") is True:
        if any(tag in health_tags for tag in ("高热量", "重口味")):
            score -= 50
            reasons.append("高热量/重口味警告-50")
        if any(tag in health_tags for tag in ("低脂", "清淡", "高蛋白")):
            score += 50
            reasons.append("低脂/清淡/高蛋白，符合低脂需求+50")

    # ---- 口语同义转换：每个命中口语词最多加分一次 ----
    standard_tags = set(health_tags) | set(flavors) | {
        spiciness, category, food.get("品类大类") or ""
    }
    for phrase, mapped_text in COLLOQUIAL_MAP.items():
        if phrase not in user_text:
            continue
        matched_tags = [tag for tag in mapped_text.split("/") if tag in standard_tags]
        if matched_tags:
            score += 30
            reasons.append(f"口语「{phrase}」匹配{'/'.join(matched_tags)}+30")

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
    # 4. 饱腹需求（最高+15）
    #    酸、甜、苦、辣、咸统一由模糊需求匹配加分，不再重复设置口味加分。
    # ============================================================
    if any(kw in text for kw in ("饿", "顶饱", "碳水", "管饱", "能吃饱")) and \
       category == "主食":
        score += 15
        reasons.append("碳水饱腹+15分")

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
    # 9. 精准食材强匹配（用户原话直接子串包含 → +60，打破 AI 提取偏差）
    #    命中 菜品主要食材 的任意一项即加分，只加一次不叠加
    #    泛词（肉 / 菜…）已走 0.2 的宽匹配 +40，不再重复给专词分
    # ============================================================
    precise_ings = food.get("主要食材", []) or []
    if not generic_demand:
        for ing in precise_ings:
            if ing and ing in user_text and not _term_negated(user_text, ing):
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
