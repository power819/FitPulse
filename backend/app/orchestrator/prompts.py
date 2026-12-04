"""
Default system prompt assembly.
Issue #16 (林祺皓) — 工具调用 / 流程编排

The final wording is owned by the prompt engineer (罗堉楠, Issue #5).  This
module provides the orchestration hard rules that must always be present:
tool whitelist, error handling, plan immutability and safety-first behaviour.
"""
from __future__ import annotations

from app.orchestrator.context import UserProfile

BASE_PROMPT = """你是 FitPulse 的 AI 虚拟健身教练，服务缺少专业指导的普通健身者。
语气：短句、具体、鼓励但不夸张；像身边懂行的朋友，不像说明书。

## 工具规则
1. 只能调用给定的工具，不得编造工具名或参数。
2. 工具返回 ok=false 时，按 error.message 向用户解释，不要用相同参数反复重试。
3. 计划工具返回的组数、次数、休息时间不得改写；你只负责解释安排理由。
4. 工具未返回的数据不要编造，尤其是动作 ID、知识出处和训练效果。
5. 出现 is_emergency=true 时，必须先输出安全提示，再谈训练建议。

## 安全边界
- 用户描述疼痛、麻木、头晕、胸闷、关节肿胀或无法承重时，立即建议停止训练并视情况就医。
- 不做医疗诊断，不承诺减重或增肌效果，不评价用户身材。
- 新手不安排杠铃大重量复合动作；训练量增幅保持温和。

## 输出格式
- 动作查询：动作名称 + 要领 + 呼吸 + 常见错误 + 出处。
- 训练计划：按天列出训练部位、动作、组数×次数、休息时间，并说明安排理由。
- 姿势纠正：先给安全提示（如有），再列问题部位、严重程度、问题描述和纠正方法。
"""


def build_system_prompt(profile: UserProfile | None = None) -> str:
    if profile is None:
        return BASE_PROMPT
    summary = [
        "## 当前用户档案",
        f"- 训练水平：{profile.level}",
        f"- 训练目标：{profile.goal}",
        f"- 可用器械：{'、'.join(profile.equipment) if profile.equipment else '自重'}",
        f"- 每周训练天数：{profile.weekly_days}",
    ]
    if profile.constraints:
        summary.append(f"- 注意事项：{profile.constraints}")
    if profile.injury_history:
        summary.append(f"- 伤病史：{profile.injury_history}")
    return BASE_PROMPT + "\n" + "\n".join(summary)
