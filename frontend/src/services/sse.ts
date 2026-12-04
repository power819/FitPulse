/**
 * SSE 客户端 — 对应《前端设计说明》§7.2
 * 三个流式接口（chat / plan/generate / correction）共用同一个解析器。
 * Issue #8（张智轩）
 */

import type { CorrectionReport, RichCard, TrainingPlan } from "../types";

export type StreamEvent =
  | { type: "session"; session_id: string }
  | { type: "thinking"; content: string }
  | { type: "tool_call"; tool: string; label: string; status: "running" | "done"; elapsedMs?: number }
  | { type: "text"; content: string }
  | { type: "card"; data: RichCard }
  | { type: "plan"; data: TrainingPlan }
  | { type: "correction"; data: CorrectionReport }
  | { type: "done" }
  | { type: "error"; error: { code: number; message: string } };

export class ApiError extends Error {
  readonly status: number;
  readonly code: number;

  constructor(status: number, code: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

/**
 * 业务错误码 → 文案（《前端设计说明》§7.4）
 * HTTP 层错误与流内 error 事件共用同一张表，保证不同失败路径的措辞一致。
 */
const ERROR_TEXT: Record<number, string> = {
  40001: "填写的信息有误，请检查后重试",
  40100: "登录已过期，请重新登录",
  40101: "登录已过期，请重新登录",
  40300: "你没有访问该功能的权限",
  40400: "内容不存在或已被删除",
  42900: "请求太频繁，请稍后再试",
  50000: "服务开小差了，请稍后重试",
  50001: "智能教练暂时繁忙，请稍后再问",
  50002: "知识库暂时不可用，请稍后再试",
  50003: "图片格式不支持或超过 10MB，请重新选择",
};

export function messageForCode(code: number): string {
  return ERROR_TEXT[code] ?? "出了点小问题，请稍后重试";
}

/**
 * 读取 SSE 流并逐条回调。
 * - 只解析 `data:` 行，忽略 `: ping` 保活注释
 * - 最后一段可能不完整，留在 buffer 里等下一块
 */
export async function streamRequest(
  path: string,
  init: RequestInit,
  onEvent: (e: StreamEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(path, { ...init, signal });

  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as
      | { code?: number; message?: string }
      | null;
    const code = body?.code ?? res.status;
    throw new ApiError(res.status, code, body?.message ?? messageForCode(code));
  }
  if (!res.body) {
    throw new ApiError(res.status, 50000, messageForCode(50000));
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() ?? "";
    for (const chunk of chunks) {
      const line = chunk.trim();
      if (!line.startsWith("data:")) continue;
      try {
        onEvent(JSON.parse(line.slice(5).trim()) as StreamEvent);
      } catch {
        // 单条坏事件不应打断整条流
      }
    }
  }
}
