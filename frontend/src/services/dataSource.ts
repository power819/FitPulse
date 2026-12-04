/**
 * 数据源开关 — Issue #15（张智轩）
 *
 * 页面只 import { dataSource }，不关心数据从哪来：
 *   VITE_USE_MOCK=true（默认）→ services/mock.ts，本地可交互
 *   VITE_USE_MOCK=false        → services/api.ts + services/sse.ts，走真实后端
 *
 * 后端（徐心铭 #7）接口就绪后：
 *   1. .env.local 里写 VITE_USE_MOCK=false
 *   2. 核对下方 toProfile / toPlan 的字段映射（snake_case → camelCase）
 *   3. 契约里没有的端点（如按周取计划）已在 TODO 里标出，先跟后端对齐
 */

import * as api from "./api";
import * as mock from "./mock";
import { streamRequest, type StreamEvent } from "./sse";
import type {
  CorrectionHistoryItem,
  CorrectionReport,
  PlanDay,
  Severity,
  TrainingPlan,
  UserProfile,
  UserStats,
} from "../types";

export const USE_MOCK = (import.meta.env.VITE_USE_MOCK ?? "true") !== "false";

export interface ChatStreamInput {
  message: string;
  /** 已上传图片的 URL；mock 模式下是 objectURL */
  images: string[];
  sessionId: string;
  onEvent: (e: StreamEvent) => void;
  signal?: AbortSignal;
}

export interface DataSource {
  fetchProfile(signal?: AbortSignal): Promise<UserProfile>;
  updateProfile(patch: Partial<UserProfile>, signal?: AbortSignal): Promise<UserProfile>;
  fetchUserStats(signal?: AbortSignal): Promise<UserStats>;
  fetchPlan(weekOffset: -1 | 0 | 1, signal?: AbortSignal): Promise<TrainingPlan>;
  togglePlanExercise(
    planId: string,
    dayIndex: number,
    exerciseId: string,
    done: boolean,
    signal?: AbortSignal
  ): Promise<void>;
  regeneratePlan(weekOffset: -1 | 0 | 1, signal?: AbortSignal): Promise<TrainingPlan>;
  analyzeCorrection(
    input: { photoUrl?: string; description: string },
    onEvent: (e: StreamEvent) => void,
    signal?: AbortSignal
  ): Promise<CorrectionReport>;
  fetchCorrectionHistory(signal?: AbortSignal): Promise<CorrectionHistoryItem[]>;
  fetchCorrectionDetail(id: string, signal?: AbortSignal): Promise<CorrectionReport>;
  streamChat(input: ChatStreamInput): Promise<void>;
  /** 上传压缩后的图片，返回可用于对话 / 纠错的 URL（§7.5） */
  uploadImage(blob: Blob, signal?: AbortSignal): Promise<string>;
}

/* ------------------------------------------------------------------ */
/* 真实接口实现                                                        */
/* ------------------------------------------------------------------ */

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
const API_PREFIX = "/api/v1";

// TODO(#7): 后端确认后删除这里的 as any，改成与 OpenAPI 对齐的入参类型
type Raw = Record<string, any>;

function toProfile(raw: Raw): UserProfile {
  return {
    nickname: raw.nickname ?? "",
    avatarUrl: raw.avatar_url ?? "",
    level: raw.level ?? "beginner",
    goal: raw.goal ?? "stay_fit",
    equipment: Array.isArray(raw.equipment) ? raw.equipment : [],
    weeklyDays: raw.weekly_days ?? 3,
  };
}

function toPlan(raw: Raw, weekOffset: -1 | 0 | 1): TrainingPlan {
  const days: PlanDay[] = (raw.days ?? []).map((d: Raw) => ({
    dayIndex: d.day_index ?? 1,
    focus: d.focus ?? "训练",
    estimatedMinutes: d.estimated_minutes ?? 40,
    exercises: (d.exercises ?? []).map((e: Raw) => ({
      id: String(e.id ?? e.exercise_id ?? ""),
      name: e.name ?? e.exercise_name ?? e.exercise?.name ?? "动作",
      sets: e.sets ?? 3,
      reps: typeof e.reps === "number" ? `${e.reps} 次` : e.reps ?? "10 次",
      restSeconds: e.rest_seconds ?? 60,
      done: Boolean(e.done ?? e.completed),
      image: e.image_urls?.[0] ?? e.exercise?.image_urls?.[0],
    })),
  }));

  return {
    id: String(raw.id ?? "current"),
    weekStart: raw.week_start ?? new Date().toISOString().slice(0, 10),
    weekOffset,
    days,
  };
}

function toSeverity(value: unknown): Severity {
  return value === "severe" || value === "moderate" ? value : "mild";
}

/** api.ts 里还没有这个端点，先就地请求，等 #7 补上再挪进去 */
async function getJson(path: string): Promise<Raw> {
  const res = await fetch(`${API_BASE}${API_PREFIX}${path}`, {
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) throw new Error(`API Error: ${res.status} ${res.statusText}`);
  return (await res.json()) as Raw;
}

function toReport(raw: Raw): CorrectionReport {
  return {
    id: String(raw.id ?? "report"),
    exerciseName: raw.exercise_name ?? "动作",
    overallAssessment: raw.overall_assessment ?? "",
    safetyNote: raw.safety_note || undefined,
    createdAt: raw.created_at ?? new Date().toISOString(),
    photoUrl: raw.photo_url,
    issues: (raw.issues ?? []).map((it: Raw, i: number) => ({
      id: String(it.id ?? `${i}`),
      bodyPart: it.body_part ?? "身体",
      severity: toSeverity(it.severity),
      problem: it.problem ?? "",
      correction: it.correction ?? "",
      reference: it.reference_url,
    })),
  };
}

const httpSource: DataSource = {
  async fetchProfile(signal) {
    void signal;
    return toProfile(await api.getProfile());
  },

  async updateProfile(patch) {
    return toProfile(
      await api.updateProfile({
        nickname: patch.nickname,
        level: patch.level,
        goal: patch.goal,
        equipment: patch.equipment,
        weekly_days: patch.weeklyDays,
      })
    );
  },

  async fetchUserStats() {
    // TODO(#7): /user/stats 目前契约只写了「统计」，字段需后端确认
    return (await api.getUserStats()) as unknown as UserStats;
  },

  async fetchPlan(weekOffset) {
    // TODO(#7): CONTRACT 只有 /plan/{id}，按周取历史需要 /plan?week_offset=
    const raw = (await api.getPlan(
      weekOffset === 0 ? "current" : weekOffset === -1 ? "last" : "next"
    )) as Raw;
    return toPlan(raw, weekOffset);
  },

  async togglePlanExercise(planId, dayIndex, exerciseId, done) {
    // TODO(#7): CONTRACT 的 toggle 是「按天」，设计文档是「按动作」，以后端最终实现为准
    await api.toggleDay(planId, dayIndex);
    void exerciseId;
    void done;
  },

  async regeneratePlan(weekOffset) {
    const raw = (await api.generatePlan()) as Raw;
    return toPlan(raw, weekOffset);
  },

  async analyzeCorrection(input, onEvent, signal) {
    let report: CorrectionReport | null = null;
    const form = new FormData();
    if (input.photoUrl) form.append("photo_url", input.photoUrl);
    form.append("description", input.description);

    await streamRequest(
      `${API_BASE}${API_PREFIX}/correction`,
      { method: "POST", body: form, signal },
      (e) => {
        if (e.type === "correction") report = toReport(e.data as unknown as Raw);
        onEvent(e);
      },
      signal
    );

    if (!report) throw new Error("分析没有返回结果，请重试");
    return report;
  },

  async fetchCorrectionHistory() {
    const raw = (await api.correctionHistory()) as Raw;
    const list: Raw[] = Array.isArray(raw) ? raw : raw.items ?? [];
    return list.map((it) => ({
      id: String(it.id),
      exerciseName: it.exercise_name ?? "动作",
      createdAt: it.created_at ?? "",
      topSeverity: toSeverity(it.top_severity),
    }));
  },

  async fetchCorrectionDetail(id) {
    return toReport(await getJson(`/correction/${id}`));
  },

  async uploadImage(blob, signal) {
    const form = new FormData();
    form.append("file", blob, "upload.jpg");
    // 不要手动设 Content-Type，交给浏览器补 boundary
    const res = await fetch(`${API_BASE}${API_PREFIX}/uploads`, { method: "POST", body: form, signal });
    if (!res.ok) throw new Error(`图片上传失败（${res.status}）`);
    const data = (await res.json()) as { url?: string };
    if (!data.url) throw new Error("图片上传失败，请重试");
    return data.url;
  },

  async streamChat({ message, images, sessionId, onEvent, signal }) {
    await streamRequest(
      `${API_BASE}${API_PREFIX}/chat`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, image_urls: images, session_id: sessionId }),
        signal,
      },
      onEvent,
      signal
    );
  },
};

export const dataSource: DataSource = USE_MOCK
  ? (mock as unknown as DataSource)
  : httpSource;
