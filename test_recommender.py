"""兼容性自检：foods_V3.json + core/rules.py。

直接跑：python test_recommender.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.rules import hard_filter, score_food

FOODS_PATH = Path(__file__).resolve().parent / "foods_V3.json"


def main():
    foods = json.loads(FOODS_PATH.read_text(encoding="utf-8"))
    print(f"✅ 菜品库加载完成：{FOODS_PATH.name}，共 {len(foods)} 道\n")

    # ---- 1. 预算 + 打分 ----
    profile = {
        "口味偏好": [],
        "忌口": [],
        "预算区间": [0, 15],
        "今日需求": "想吃面",
        "用餐场景": None,
        "天气": None,
    }
    user_text = "想吃面，预算15元"
    kept = hard_filter(foods, profile, user_text=user_text)
    assert kept, "硬过滤后不应为空"
    assert all(f["价格"] <= 15 for f in kept), "存在超预算菜品"
    print(f"【预算过滤】通过 {len(kept)} 道，全部 ≤ 15 元")

    scored = sorted(
        [(f, *score_food(f, profile, user_text=user_text)) for f in kept],
        key=lambda x: x[1], reverse=True,
    )
    top5 = scored[:5]
    print("【加权打分】Top5：")
    for food, score, reasons in top5:
        print(f"  {food['名称']}（{food['品类大类']}/{food['品类']}）{score}分")
    assert all(isinstance(s, int) for _, s, _ in scored), "分数应为整数"
    assert all("最终得分" in rs[-1] for _, _, rs in scored), "缺少最终得分原因"

    # ---- 2. 菜系大类兼容 ----
    western = hard_filter(foods, {"预算区间": None}, user_text="想吃西餐")
    assert western and all(f["菜系大类"] == "西餐" for f in western), "菜系大类过滤失效"
    print(f"【菜系大类】“想吃西餐”命中 {len(western)} 道，全部属于西餐")

    # ---- 3. 推荐搭配结构 ----
    ids = {f["id"] for f in foods}
    for food in foods:
        pairs = food.get("推荐搭配") or []
        assert len(pairs) == 2, f"{food['id']} 推荐搭配不是 2 个"
        assert food["id"] not in pairs, f"{food['id']} 搭配包含自身"
        assert all(pid in ids for pid in pairs), f"{food['id']} 搭配引用了不存在的 ID"
    print(f"【推荐搭配】{len(foods)} 条全部为 2 个合法 ID")

    print("\n数据源已切换至 foods_V3.json，代码兼容性修复完成，测试通过。")


if __name__ == "__main__":
    main()
