from app.tools.router import (
    INTENT_CHITCHAT,
    INTENT_EXERCISE,
    INTENT_PLAN,
    INTENT_POSTURE,
    IntentRouter,
    route_intent,
)


async def test_image_always_routes_to_posture():
    result = await IntentRouter().classify("深蹲怎么做", images=["https://localhost/a.jpg"])
    assert result.intent == INTENT_POSTURE
    assert result.confidence == 1.0
    assert result.method == "image"


async def test_strong_keyword_routes_to_exercise():
    result = await IntentRouter().classify("深蹲怎么做")
    assert result.intent == INTENT_EXERCISE
    assert result.confidence == 0.9
    assert result.should_prefetch


async def test_plan_keywords():
    result = await IntentRouter().classify("帮我安排一个周计划")
    assert result.intent == INTENT_PLAN
    assert result.confidence == 0.9


async def test_weak_keyword_does_not_prefetch():
    result = await IntentRouter().classify("最近想增肌")
    assert result.intent == INTENT_PLAN
    assert result.confidence == 0.7
    assert not result.should_prefetch


async def test_history_continuation():
    history = [{"role": "user", "content": "给我个计划", "intent": INTENT_PLAN}]
    result = await IntentRouter().classify("好的", history=history)
    assert result.intent == INTENT_PLAN
    assert result.method == "history"


async def test_fallback_is_chitchat():
    result = await IntentRouter().classify("你好呀")
    assert result.intent == INTENT_CHITCHAT
    assert result.confidence == 0.5


async def test_llm_classifier_fallback():
    async def classifier(message, history):
        return "progress_query", 0.83

    result = await IntentRouter(classifier).classify("我最近表现怎么样")
    assert result.intent == "progress_query"
    assert result.confidence == 0.83
    assert result.method == "llm"


def test_backward_compatible_route_intent():
    assert route_intent("深蹲怎么做")[0] == "query_exercise"
    assert route_intent("随便", has_image=True)[0] == "correct_posture"
