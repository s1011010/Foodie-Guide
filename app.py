"""校园美食推荐助手 Demo（入口）

只问用户一句"今天怎么样？"，AI 从自然语言中抽取饮食画像，
再走 硬性过滤 → 规则打分 Top5 → AI 精选 3 个。
本文件只负责终端交互；规则在 core/rules.py，大模型调用在 core/ai_utils.py。
"""
import json
from pathlib import Path

from core.ai_utils import extract_profile, ai_pick, vprint
from core.rules import hard_filter, score_food


def load_foods():
    """读取菜品库"""
    path = Path(__file__).with_name("foods.json")
    return json.loads(path.read_text(encoding="utf-8"))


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
