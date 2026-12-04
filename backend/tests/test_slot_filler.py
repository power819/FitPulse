from app.orchestrator.context import UserProfile
from app.orchestrator.slot_filler import (
    extract_exercise_name,
    fill_slots,
    required_missing,
)
from app.tools.router import INTENT_EXERCISE, INTENT_PLAN, INTENT_POSTURE


def test_plan_slots_from_message():
    slots = fill_slots(
        INTENT_PLAN,
        "我是新手，想增肌，每周3天，每次45分钟，宿舍只有弹力带",
        [],
        None,
    )
    assert slots["level"] == "beginner"
    assert slots["goal"] == "build_muscle"
    assert slots["weekly_days"] == 3
    assert slots["session_minutes"] == 45
    assert "resistance_band" in slots["equipment"]
    assert "bodyweight" in slots["equipment"]
    assert "宿舍" in slots["constraints"]


def test_profile_prefills_missing_slots():
    profile = UserProfile(
        user_id="u1",
        level="beginner",
        goal="lose_weight",
        equipment=["bodyweight", "dumbbell"],
        weekly_days=4,
        session_minutes=30,
    )
    slots = fill_slots(INTENT_PLAN, "给我一个训练计划", [], profile)
    assert slots["level"] == "beginner"
    assert slots["goal"] == "lose_fat"
    assert slots["weekly_days"] == 4
    assert required_missing(INTENT_PLAN, slots) == []


def test_exercise_slot_extraction():
    slots = fill_slots(INTENT_EXERCISE, "深蹲怎么做", [], None)
    assert slots["name"] == "深蹲"
    assert extract_exercise_name("平板支撑练哪里") == "平板支撑"
    assert extract_exercise_name("请问哑铃卧推的动作要领") == "哑铃卧推"


def test_posture_requires_image():
    slots = fill_slots(INTENT_POSTURE, "帮我看看动作标准吗", [], None)
    assert required_missing(INTENT_POSTURE, slots) == ["image_url"]
    slots = fill_slots(
        INTENT_POSTURE, "帮我看看动作标准吗", ["https://localhost/a.jpg"], None
    )
    assert slots["image_url"] == "https://localhost/a.jpg"


def test_missing_required_slots():
    slots = fill_slots(INTENT_PLAN, "给我一个计划", [], None)
    assert set(required_missing(INTENT_PLAN, slots)) == {
        "level",
        "goal",
        "weekly_days",
    }


def test_weekly_days_accepts_bare_answer():
    # 用户被追问「每周能练几天」后，可能只回「3天」「三天」「一周练三次」等
    for text in ("3天", "三天", "一周练三次", "每周去四次", "一周3天"):
        slots = fill_slots(INTENT_PLAN, text, [], None)
        assert "weekly_days" in slots, text
        assert slots["weekly_days"] in (3, 4), text
