"""重新生成 foods_V3.json 的「推荐搭配」。

规则：
1. 多样性：每种菜的搭配组合互不相同（不会出现两个菜拥有完全相同的两条搭配）。
2. 流食/粥类：粥、汤羹类优先配包子、饼、小菜等，不配大鱼大肉（硬菜）。
3. 早餐类：油条、豆浆、包子、粥等早餐优先配同类早餐，避免水果捞、龟苓膏等甜品。
4. 口味灾难：重辣/中辣菜继续配解腻饮品；甜味为主的菜不配苦涩饮品（苦瓜汁、苦荞茶等）。
"""
import json
import random
from collections import Counter
from pathlib import Path

random.seed(20261207)

PATH = Path(__file__).resolve().parent / "foods_V3.json"
foods = json.loads(PATH.read_text(encoding="utf-8"))


# ---------------- 基础判断 ----------------
def big(f):
    return f.get("品类大类") or ""


def cat(f):
    return f.get("品类") or ""


def name(f):
    return f.get("名称") or ""


def scenes(f):
    return f.get("适宜场景") or []


def tastes(f):
    return f.get("口味") or []


def spicy_level(f):
    return f.get("辣度") or "不辣"


def is_drink(f):
    return big(f) == "饮品"


def is_dessert(f):
    return big(f) == "甜品"


def is_soup(f):
    return big(f) == "汤羹" or cat(f) == "汤"


def is_porridge(f):
    return cat(f) == "粥" or "粥" in name(f)


def is_hard_dish(f):
    return cat(f) == "硬菜"


def is_bun_or_bing(f):
    return cat(f) in {"包子", "饼", "馒头", "煎饼", "蛋制品"} or any(
        k in name(f) for k in ("包子", "饼", "馒头", "花卷", "小笼", "烧麦")
    )


def is_light_side(f):
    return cat(f) in {"凉菜", "沙拉"} or any(
        k in name(f) for k in ("小菜", "泡菜", "咸菜", "拌", "沙拉")
    )


def is_breakfast(f):
    if "早餐" in scenes(f):
        return True
    if cat(f) in {"粥", "包子", "馒头", "煎饼", "蛋制品"}:
        return True
    return any(
        k in name(f)
        for k in ("豆浆", "油条", "包子", "粥", "煎饼", "馒头", "花卷", "小笼", "烧麦", "茶叶蛋", "肠粉")
    )


def is_spicy(f):
    return spicy_level(f) in ("重辣", "中辣") or "辣" in tastes(f) or "麻" in tastes(f)


def is_sweet_main(f):
    """甜味为主的菜（甜点、饮品不算，它们是甜的本来就没问题）。"""
    return "甜" in tastes(f) and not is_drink(f) and not is_dessert(f) and not is_spicy(f)


def is_bitter_drink(f):
    """苦涩/刺激饮品：苦瓜汁、苦荞茶、咖啡等，不适合配甜味菜。"""
    return is_drink(f) and (
        cat(f) == "咖啡"
        or "咖啡" in name(f)
        or any(k in name(f) for k in ("苦瓜", "苦荞", "苦丁", "莲子心"))
        or "苦" in tastes(f)
    )


def is_cleansing_drink(f):
    """解腻/清爽饮品：酸梅汤、柠檬水、酸奶、茶等（排除苦味饮品）。"""
    if not is_drink(f) or is_bitter_drink(f):
        return False
    if any(k in name(f) for k in ("酸梅", "柠檬", "酸奶", "山楂", "陈皮", "茶", "汽水", "气泡")):
        return True
    return "解腻" in (f.get("健康标签") or [])


# ---------------- 候选池 ----------------
DRINKS = [f for f in foods if is_drink(f)]
MILD_DRINKS = [f for f in DRINKS if not is_bitter_drink(f)]
CLEANSING_DRINKS = [f for f in DRINKS if is_cleansing_drink(f)] or MILD_DRINKS
SOUPS = [f for f in foods if is_soup(f)]
STAPLES = [f for f in foods if big(f) == "主食"]
MAINS = [f for f in foods if big(f) == "菜肴" and not is_hard_dish(f)]
HARD_DISHES = [f for f in foods if is_hard_dish(f)]
SNACKS = [f for f in foods if big(f) == "小吃"]
DESSERTS = [f for f in foods if is_dessert(f)]
LIGHT_SIDES = [f for f in foods if is_light_side(f)]
BUN_BING = [f for f in foods if is_bun_or_bing(f) and not is_dessert(f)]
BREAKFAST = [f for f in foods if is_breakfast(f) and not is_dessert(f)]


def _uniq(items):
    seen = set()
    out = []
    for x in items:
        if x["id"] not in seen:
            seen.add(x["id"])
            out.append(x)
    return out


def slot_pools(f):
    """返回 (主搭配候选池, 次搭配候选池)。"""
    breakfast_pool = _uniq([
        x for x in BUN_BING + BREAKFAST
        if not is_dessert(x) and not is_bitter_drink(x)
    ])

    if is_porridge(f) or is_soup(f):
        # 规则1：流食/粥类 → 包子、饼、小菜，排除硬菜
        soft_pool = _uniq([
            x for x in BUN_BING + LIGHT_SIDES + BREAKFAST
            if not is_dessert(x) and not is_bitter_drink(x)
        ])
        if is_spicy(f):
            # 规则3：辣味汤品仍保留解腻饮品
            return soft_pool, CLEANSING_DRINKS
        return soft_pool, soft_pool

    if is_breakfast(f):
        # 规则2：早餐 → 同类早餐，排除甜品
        if is_spicy(f):
            return breakfast_pool, CLEANSING_DRINKS
        return breakfast_pool, breakfast_pool

    if is_drink(f):
        return _uniq(STAPLES + SNACKS), _uniq(LIGHT_SIDES + SNACKS)

    if is_dessert(f):
        # 甜品配温和饮品/轻食
        return MILD_DRINKS, _uniq(LIGHT_SIDES + SNACKS)

    if is_spicy(f):
        # 规则3：重辣/中辣 → 解腻饮品 + 主食/小菜
        return CLEANSING_DRINKS, _uniq(MAINS + LIGHT_SIDES + SNACKS)

    if is_sweet_main(f):
        # 规则3：甜味菜 → 温和茶饮/果汁（排除苦涩饮品）
        return MILD_DRINKS, _uniq(LIGHT_SIDES + SNACKS)

    if big(f) == "菜肴":
        return _uniq(STAPLES + BUN_BING), _uniq(MILD_DRINKS + LIGHT_SIDES + SOUPS)

    if big(f) == "小吃":
        return _uniq(STAPLES + SOUPS), _uniq(MILD_DRINKS + SNACKS)

    # 主食
    return _uniq(MAINS + LIGHT_SIDES), _uniq(MILD_DRINKS + SOUPS)


# ---------------- 生成搭配（保证组合唯一 + 用量均衡） ----------------
used_pairs = set()
usage = Counter()


def valid_candidate(food, cand):
    if cand["id"] == food["id"]:
        return False
    # 不与自身同品类重复（如粥配粥、包子配包子）
    if cat(cand) == cat(food) and big(cand) == big(food):
        return False
    return True


def pick_pair(food):
    pool_a, pool_b = slot_pools(food)
    pool_a = [x for x in pool_a if valid_candidate(food, x)]
    pool_b = [x for x in pool_b if valid_candidate(food, x)]
    if not pool_a or not pool_b:
        pool_a = pool_a or [x for x in foods if valid_candidate(food, x)]
        pool_b = pool_b or pool_a

    def score_of(a, b):
        same_big_penalty = 1.5 if (big(a) == big(b) and big(a) != "小吃") else 0.0
        return usage[a["id"]] + usage[b["id"]] + same_big_penalty + random.random() * 0.8

    cands = []
    for a in pool_a:
        for b in pool_b:
            if a["id"] == b["id"]:
                continue
            key = tuple(sorted((a["id"], b["id"])))
            if key in used_pairs:
                continue
            cands.append((score_of(a, b), key, a, b))

    if not cands:
        # 兜底：组合已被用尽时，允许与别家共享同一组合，但绝不突破上述搭配规则
        for a in pool_a:
            for b in pool_b:
                if a["id"] == b["id"]:
                    continue
                cands.append((score_of(a, b), tuple(sorted((a["id"], b["id"]))), a, b))

    cands.sort(key=lambda x: x[0])
    _, key, a, b = cands[0]
    used_pairs.add(key)
    usage[a["id"]] += 1
    usage[b["id"]] += 1
    return a["id"], b["id"]


# ---------------- 自检 ----------------
def rule_stats(by_id):
    soup_bad, breakfast_bad, sweet_bad = [], [], []
    for f in foods:
        partners = [by_id[p] for p in f["推荐搭配"]]
        if is_porridge(f) or is_soup(f):
            if any(is_hard_dish(p) for p in partners):
                soup_bad.append(f["名称"])
        if is_breakfast(f) and not (is_porridge(f) or is_soup(f)):
            if any(is_dessert(p) for p in partners):
                breakfast_bad.append(f["名称"])
        if is_sweet_main(f):
            if any(is_bitter_drink(p) for p in partners):
                sweet_bad.append(f["名称"])
    spicy_ok = sum(
        1 for f in foods if is_spicy(f)
        and any(is_cleansing_drink(by_id[p]) for p in f["推荐搭配"])
    )
    spicy_total = sum(1 for f in foods if is_spicy(f))
    return soup_bad, breakfast_bad, sweet_bad, spicy_ok, spicy_total


def main():
    """重新生成「推荐搭配」并写回 foods_V3.json；可重复调用。"""
    global used_pairs, usage
    used_pairs = set()
    usage = Counter()
    random.seed(20261207)

    for f in foods:
        f["推荐搭配"] = list(pick_pair(f))

    # ---------------- 写回文件（保持一对象一行的数组格式） ----------------
    text = "[\n" + ",\n".join(json.dumps(f, ensure_ascii=False) for f in foods) + "\n]\n"
    PATH.write_text(text, encoding="utf-8")

    by_id = {f["id"]: f for f in foods}
    pair_sets = [tuple(sorted(f["推荐搭配"])) for f in foods]
    dup_pairs = [k for k, v in Counter(pair_sets).items() if v > 1]
    bad_ids = [
        f["id"] for f in foods
        if len(f["推荐搭配"]) != 2
        or any(p not in by_id for p in f["推荐搭配"])
        or f["id"] in f["推荐搭配"]
    ]

    soup_bad, breakfast_bad, sweet_bad, spicy_ok, spicy_total = rule_stats(by_id)
    max_use = usage.most_common(5)

    print(f"已重写 {PATH.name}，共 {len(foods)} 条")
    print(f"重复组合数：{len(dup_pairs)}")
    print(f"非法搭配数：{len(bad_ids)}")
    print(f"粥/汤配到硬菜：{len(soup_bad)} {soup_bad[:5]}")
    print(f"早餐配到甜品：{len(breakfast_bad)} {breakfast_bad[:5]}")
    print(f"甜味菜配到苦饮：{len(sweet_bad)} {sweet_bad[:5]}")
    print(f"辣味菜配到解腻饮品：{spicy_ok}/{spicy_total}")
    print(f"搭配元素使用频次 Top5：{[(by_id[i]['名称'], c) for i, c in max_use]}")


if __name__ == "__main__":
    main()
