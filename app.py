"""校园美食推荐助手 Demo（入口）

只问用户一句"今天怎么样？"，AI 仅抽取饮食画像，不参与选菜；
随后走 偏好过滤 → 纯规则打分排序 → 直接输出前三名及完整明细。
本文件只负责终端交互；规则在 core/rules.py，画像抽取在 core/ai_utils.py。
"""
import json
from datetime import datetime
from pathlib import Path

from core.ai_utils import extract_profile, vprint
from core.rules import hard_filter, score_food

HISTORY_PATH = Path(__file__).with_name("history.json")


def load_foods():
    """读取菜品库"""
    # 修正：统一使用 foods_V3.json（Linux / 云端区分大小写）
    path = Path(__file__).resolve().parent / "foods_V3.json"
    return json.loads(path.read_text(encoding="utf-8"))


def save_history(food_id, weight):
    """把最终选择的菜品 id、日期和权重追加到 history.json"""
    try:
        records = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        if not isinstance(records, list):
            records = []
    except (FileNotFoundError, json.JSONDecodeError):
        records = []
    records.append({
        "id": food_id,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "weight": weight,
    })
    HISTORY_PATH.write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def match_chosen_food(ans, picks, foods):
    """从用户回答中匹配菜名：先匹配本轮推荐，再匹配整个菜品库"""
    for item in picks:
        food = item[0]
        if food["名称"] in ans:
            return food
    for food in foods:
        if food["名称"] in ans:
            return food
    return None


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
    filtered = hard_filter(available_foods, profile, user_text=user_text)
    names = "、".join(f["名称"] for f in filtered) or "无"
    vprint(f"[2] 硬性过滤后剩 {len(filtered)} 个（{names}）")
    if not filtered:
        print("没有符合条件的菜品，换个说法试试吧。")
        return True, []

    # --- 第3步：纯规则打分，直接取前三名 ---
    scored = []
    for food in filtered:
        res = score_food(food, profile, user_text)
        if isinstance(res, tuple) and len(res) >= 2:
            final_score, reasons = res[0], res[1]
            details = res[2] if len(res) > 2 else {}
        else:
            final_score, reasons, details = res, [], {}
        scored.append((food, final_score, reasons, details))
        
    scored.sort(key=lambda x: x[1], reverse=True)
    top3 = scored[:3]

    vprint("[3] 纯规则打分 Top5（最终只按该顺序取前3）：")
    for food, score, reasons, details in scored[:5]:
        base = details.get('base_score', score) if isinstance(details, dict) else score
        hist = details.get('history_score', 0) if isinstance(details, dict) else 0
        vprint(f"    {food['名称']}（{food['价格']}元）基础{base} + 历史{hist} = {score}分")

    # --- 最终输出 ---
    print("\n🍽️ 今日推荐（100% 规则排序，AI 不参与选菜）")
    for i, (food, score, reasons, details) in enumerate(top3, 1):
        base = details.get('base_score', score) if isinstance(details, dict) else score
        hist = details.get('history_score', 0) if isinstance(details, dict) else 0
        print(f"\n  {i}. {food['名称']}（¥{food['价格']}）")
        print(f"     基础分：{base} | 历史加分：{hist} | 最终总分：{score}")
        for reason in reasons:
            print(f"       · {reason}")
    print()
    
    # 返回格式需兼容后续逻辑
    picks = [(food, "；".join(reasons)) for food, score, reasons, details in top3]
    return True, picks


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
            continue

        if not picks:
            break

        for item in picks:
            food = item[0]
            excluded_ids.add(food["id"])

        ans = input("\n想好吃啥了吗？\n> ").strip()
        neg_keywords = ["不", "没", "否", "换", "算了"]
        if any(k in ans for k in neg_keywords):
            question = "想吃点什么？"
            continue

        chosen = match_chosen_food(ans, picks, foods) if ans else None
        if chosen:
            save_history(chosen["id"], 5)
        else:
            save_history(picks[0][0]["id"], 1)
        break


if __name__ == "__main__":
    main()