import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { ChatImage, ChatMessage, RichCard } from "../types";
import { dataSource } from "../services/dataSource";
import { messageForCode, type StreamEvent } from "../services/sse";

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/** 把后端 card 事件（card_type + payload）转成前端 RichCard */
function toRichCard(raw: { card_type?: string; payload?: Record<string, unknown> }): RichCard | undefined {
  const p = (raw?.payload ?? {}) as Record<string, any>;
  if (raw?.card_type === "exercise") {
    return {
      kind: "exercise",
      name: p.name ?? "动作",
      muscles: Array.isArray(p.target_muscles) ? p.target_muscles : [],
      steps: splitSteps(p.instructions ?? ""),
      breathing: p.breathing ?? "",
      commonErrors: Array.isArray(p.common_errors)
        ? p.common_errors.map((e: any) => (typeof e === "string" ? e : e?.error ?? ""))
        : [],
      reference: p.source ?? "",
      image: Array.isArray(p.image_urls) ? p.image_urls[0] : undefined,
    };
  }
  if (raw?.card_type === "plan") {
    const days = Array.isArray(p.days) ? p.days : [];
    return {
      kind: "plan",
      planId: p.plan_id ?? p.id ?? "",
      headline: `本周 ${days.length} 练`,
      weeklyDays: days.length,
      focuses: days.map((d: any) => d.focus ?? d.focus_area ?? ""),
    };
  }
  if (raw?.card_type === "correction") {
    const issues = Array.isArray(p.issues) ? p.issues : [];
    return {
      kind: "correction",
      exerciseName: p.detected_exercise ?? "动作",
      issueCount: issues.length,
      severeCount: issues.filter((i: any) => i?.severity === "severe").length,
    };
  }
  return undefined;
}

function splitSteps(markdown: string): string[] {
  return markdown
    .split("\n")
    .map((line) => line.replace(/^[#*\-|>]+/, "").trim())
    .filter((line) => line.length > 0 && !line.includes("---"))
    .slice(0, 8);
}

export interface ChatApi {
  messages: ChatMessage[];
  streamingId: string | null;
  send: (text: string, images?: ChatImage[]) => void;
  retry: (assistantId: string) => void;
  reset: () => void;
  stop: () => void;
}

const ChatContext = createContext<ChatApi | null>(null);

/**
 * 对话状态机（设计说明 §6.3）。
 *
 * 状态放在路由外层的 Provider 里，所以切到「计划 / 纠错 / 我的」再切回来，
 * 聊天记录仍在（组件卸载不销毁状态）。注意：刷新页面仍会重置，跨刷新的历史
 * 需要后端提供历史接口（Message 已落库，但还没有读取端点）。
 */
export function ChatProvider({ children }: { children: ReactNode }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streamingId, setStreamingId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const sessionRef = useRef("");
  const mountedRef = useRef(true);
  const messagesRef = useRef<ChatMessage[]>([]);

  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, []);

  const patch = useCallback((id: string, updater: (m: ChatMessage) => ChatMessage) => {
    setMessages((prev) => prev.map((m) => (m.id === id ? updater(m) : m)));
  }, []);

  const run = useCallback(
    async (assistantId: string, message: string, images: ChatImage[]) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setStreamingId(assistantId);

      const onEvent = (event: StreamEvent) => {
        if (!mountedRef.current) return;
        switch (event.type) {
          case "session":
            sessionRef.current = event.session_id;
            break;
          case "thinking":
            patch(assistantId, (m) => ({ ...m, thinking: event.content }));
            break;
          case "tool_call": {
            const tc = event as unknown as {
              tool: string;
              status: string;
              label?: string;
              args_summary?: string;
              summary?: string;
              elapsedMs?: number;
            };
            const label = tc.label ?? tc.args_summary ?? tc.summary ?? tc.tool;
            patch(assistantId, (m) => {
              const list = [...(m.toolCalls ?? [])];
              const runningIndex = list.findIndex((c) => c.tool === tc.tool && c.status === "running");
              if (tc.status === "running") {
                list.push({
                  id: `tc-${tc.tool}-${Date.now()}`,
                  tool: tc.tool,
                  label,
                  status: "running",
                });
              } else if (runningIndex >= 0) {
                list[runningIndex] = {
                  ...list[runningIndex],
                  status: "done",
                  elapsedMs: tc.elapsedMs,
                  label: label || list[runningIndex].label,
                };
              }
              return { ...m, toolCalls: list, thinking: undefined };
            });
            break;
          }
          case "text":
            patch(assistantId, (m) => ({
              ...m,
              text: m.text + event.content,
              thinking: undefined,
              status: "streaming",
            }));
            break;
          case "card": {
            const card = toRichCard(event as unknown as { card_type?: string; payload?: Record<string, unknown> });
            if (card) patch(assistantId, (m) => ({ ...m, card }));
            break;
          }
          case "done":
            patch(assistantId, (m) => ({ ...m, status: "complete", thinking: undefined }));
            setStreamingId(null);
            break;
          case "error": {
            const err = event as unknown as {
              code?: string | number;
              message?: string;
              content?: string;
              retryable?: boolean;
              error?: { code: number; message: string };
            };
            const message = err.message ?? err.content ?? err.error?.message;
            const code = err.code ?? err.error?.code;
            patch(assistantId, (m) => ({
              ...m,
              status: "error",
              thinking: undefined,
              errorMessage: message || messageForCode(Number(code ?? 50000)),
            }));
            setStreamingId(null);
            controller.abort();
            break;
          }
          default:
            break;
        }
      };

      try {
        await dataSource.streamChat({
          message,
          images: images.map((img) => img.url),
          sessionId: sessionRef.current,
          onEvent,
          signal: controller.signal,
        });
        if (mountedRef.current) {
          patch(assistantId, (m) => (m.status === "streaming" ? { ...m, status: "complete" } : m));
        }
      } catch (error) {
        if (isAbortError(error)) {
          // 用户取消或组件卸载：保留已收到的内容，不弹错
          if (mountedRef.current) {
            patch(assistantId, (m) => ({
              ...m,
              status: m.text ? "complete" : "error",
              errorMessage: m.text ? undefined : "已取消本次回答",
            }));
          }
        } else if (mountedRef.current) {
          patch(assistantId, (m) => ({
            ...m,
            status: "error",
            thinking: undefined,
            errorMessage: error instanceof Error ? error.message : "网络开小差了，请重试",
          }));
        }
      } finally {
        if (mountedRef.current) setStreamingId(null);
      }
    },
    [patch]
  );

  const send = useCallback(
    (text: string, images: ChatImage[] = []) => {
      const trimmed = text.trim();
      if (!trimmed && images.length === 0) return;

      const stamp = Date.now();
      const userMessage: ChatMessage = {
        id: `u-${stamp}`,
        role: "user",
        text: trimmed,
        status: "complete",
        images: images.length ? images : undefined,
      };
      const assistantMessage: ChatMessage = {
        id: `a-${stamp}`,
        role: "assistant",
        text: "",
        status: "streaming",
      };

      setMessages((prev) => [...prev, userMessage, assistantMessage]);
      void run(assistantMessage.id, trimmed, images);
    },
    [run]
  );

  const retry = useCallback(
    (assistantId: string) => {
      const previous = messagesRef.current;
      const index = previous.findIndex((m) => m.id === assistantId);
      if (index < 0) return;
      const userMessage = [...previous.slice(0, index)].reverse().find((m) => m.role === "user");
      if (!userMessage) return;

      setMessages((list) =>
        list.map((m) =>
          m.id === assistantId
            ? { ...m, text: "", card: undefined, toolCalls: [], status: "streaming" as const, errorMessage: undefined }
            : m
        )
      );
      void run(assistantId, userMessage.text, userMessage.images ?? []);
    },
    [run]
  );

  const reset = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setMessages([]);
    setStreamingId(null);
    sessionRef.current = "";
  }, []);

  const stop = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  const value = useMemo<ChatApi>(
    () => ({ messages, streamingId, send, retry, reset, stop }),
    [messages, streamingId, send, retry, reset, stop]
  );

  return <ChatContext.Provider value={value}>{children}</ChatContext.Provider>;
}

export function useChat(): ChatApi {
  const ctx = useContext(ChatContext);
  if (!ctx) throw new Error("useChat 必须在 <ChatProvider> 内使用");
  return ctx;
}
