/**
 * 动作纠错页 — 用户端页面 3
 * Issue #8 / #15（张智轩）
 *
 * 状态机：idle → previewing → analyzing(thinking / tool_call / text) → result | error
 * 分析过程保留缩略图占位，可随时取消；结果按 severity 排序，安全提示常驻。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type { CorrectionHistoryItem, CorrectionReport } from "../types";
import { dataSource } from "../services/dataSource";
import { prepareImage } from "../services/image";
import { type StreamEvent } from "../services/sse";
import { formatMonthDay } from "../utils/date";
import { exerciseImage } from "../utils/exerciseImage";
import UploadArea from "../components/correction/UploadArea";
import CorrectionResult from "../components/correction/CorrectionResult";
import CorrectionHistory from "../components/correction/CorrectionHistory";
import ErrorBanner from "../components/common/ErrorBanner";
import Toast from "../components/common/Toast";
import Icon from "../components/common/Icon";
import { useToast } from "../hooks/useToast";

type Stage = "idle" | "previewing" | "analyzing" | "result" | "error";

export default function CorrectionPage() {
  const [stage, setStage] = useState<Stage>("idle");
  const [preview, setPreview] = useState<string | null>(null);
  const [description, setDescription] = useState("");
  const [report, setReport] = useState<CorrectionReport | null>(null);
  const [activeId, setActiveId] = useState<string | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [statusLine, setStatusLine] = useState("");
  const [toolLine, setToolLine] = useState("");
  const [history, setHistory] = useState<CorrectionHistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const { toast, show } = useToast();
  const abortRef = useRef<AbortController | null>(null);
  const objectUrlRef = useRef<string | null>(null);
  const photoBlobRef = useRef<Blob | null>(null);
  const topRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    dataSource
      .fetchCorrectionHistory(controller.signal)
      .then(setHistory)
      .catch(() => undefined)
      .finally(() => setHistoryLoading(false));
    return () => controller.abort();
  }, []);

  useEffect(() => {
    return () => {
      if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current);
      abortRef.current?.abort();
    };
  }, []);

  const resetPhoto = () => {
    if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current);
    objectUrlRef.current = null;
    photoBlobRef.current = null;
    setPreview(null);
    setReport(null);
    setActiveId(undefined);
    setError(null);
    setStatusLine("");
    setToolLine("");
    setStage("idle");
  };

  const selectFiles = async (files: File[]) => {
    try {
      const prepared = await prepareImage(files[0]);
      if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = prepared.previewUrl;
      photoBlobRef.current = prepared.blob;
      setPreview(prepared.previewUrl);
      setReport(null);
      setError(null);
      setStage("previewing");
    } catch (e) {
      show(e instanceof Error ? e.message : "图片处理失败", "error");
    }
  };

  const analyze = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setStage("analyzing");
    setError(null);
    setStatusLine("正在识别动作与拍摄角度…");
    setToolLine("");

    const handleEvent = (event: StreamEvent) => {
      if (event.type === "thinking") setStatusLine(event.content);
      if (event.type === "tool_call") {
        setToolLine(event.status === "running" ? `${event.label}…` : `${event.label} · 已完成`);
      }
      if (event.type === "text") setStatusLine("正在整理纠错建议…");
    };

    try {
      // 先上传再分析，接口只接收 URL（§7.5）
      const photoUrl = photoBlobRef.current
        ? await dataSource.uploadImage(photoBlobRef.current, controller.signal)
        : preview ?? undefined;

      const next = await dataSource.analyzeCorrection(
        { photoUrl, description },
        handleEvent,
        controller.signal
      );
      setReport(next);
      setActiveId(next.id);
      setStage("result");
      setHistory((prev) => [
        { id: next.id, exerciseName: next.exerciseName, createdAt: next.createdAt, topSeverity: next.issues[0]?.severity ?? "mild" },
        ...prev.filter((h) => h.id !== next.id),
      ]);
      topRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") {
        setStage(preview ? "previewing" : "idle");
        return;
      }
      setError(e instanceof Error ? e.message : "分析失败了，请稍后重试");
      setStage("error");
    }
  }, [preview, description]);

  const openHistory = async (id: string) => {
    if (stage === "analyzing") return;
    setActiveId(id);
    try {
      const detail = await dataSource.fetchCorrectionDetail(id);
      setReport(detail);
      setError(null);
      setStage("result");
      topRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      show(e instanceof Error ? e.message : "记录加载失败", "error");
    }
  };

  const analyzing = stage === "analyzing";

  return (
    <div ref={topRef} className="page-container pb-24">
      <header className="sticky top-0 z-20 bg-gradient-to-r from-brand-500 to-brand-400 px-4 pb-3 pt-4 text-white shadow-sm">
        <h1 className="text-[17px] font-semibold leading-tight">动作纠错</h1>
        <p className="mt-0.5 text-[11px] text-white/80">上传训练照片，AI 按严重程度列出问题</p>
      </header>

      <div className="space-y-4 p-4">
        {stage !== "result" && (
          <>
            <UploadArea preview={preview} onSelect={selectFiles} onClear={resetPhoto} disabled={analyzing} />

            {preview && !analyzing && (
              <label className="block">
                <span className="text-[11px] text-gray-500">补充说明（可选）</span>
                <input
                  value={description}
                  onChange={(e) => setDescription(e.target.value.slice(0, 200))}
                  maxLength={200}
                  placeholder="比如：做的时候腰有点疼"
                  className="mt-1 w-full rounded-xl border border-gray-200 px-3 py-2 text-[13px] focus:border-brand-400 focus:outline-none focus:ring-2 focus:ring-brand-500/30"
                />
                <span className="mt-0.5 block text-right text-[10px] text-gray-400">{description.length}/200</span>
              </label>
            )}

            {preview && !analyzing && (
              <button
                type="button"
                onClick={analyze}
                className="w-full rounded-full bg-brand-500 py-3 text-sm font-medium text-white shadow-sm transition hover:bg-brand-600 active:scale-[0.99] motion-reduce:active:scale-100"
              >
                开始分析
              </button>
            )}

            {analyzing && (
              <div className="rounded-2xl border border-gray-100 bg-white p-4 shadow-sm" aria-live="polite">
                <div className="flex items-center gap-2">
                  <span className="h-4 w-4 animate-spin rounded-full border-2 border-brand-200 border-t-brand-500" aria-hidden />
                  <p className="text-[13px] font-medium text-gray-800">教练正在看你的照片</p>
                </div>
                <ul className="mt-3 space-y-1.5 text-[11.5px] text-gray-500">
                  <li className="flex items-center gap-1.5">
                    <Icon name="check" className="h-3.5 w-3.5 text-green-500" />
                    {statusLine || "正在识别动作…"}
                  </li>
                  {toolLine && (
                    <li className="flex items-center gap-1.5">
                      <Icon name="spark" className="h-3.5 w-3.5 text-brand-500" />
                      {toolLine}
                    </li>
                  )}
                </ul>
                <button
                  type="button"
                  onClick={() => abortRef.current?.abort()}
                  className="mt-3 text-[11px] text-gray-400 underline"
                >
                  取消分析
                </button>
              </div>
            )}

            {stage === "error" && error && (
              <ErrorBanner message={error} onRetry={analyze} />
            )}

            {!preview && (
              <p className="text-center text-[10px] text-gray-400">照片仅用于本次分析，不会公开展示</p>
            )}
          </>
        )}

        {stage === "result" && report && (
          <>
            <div className="flex items-center gap-3 rounded-2xl border border-gray-100 bg-white p-3 shadow-sm">
              {preview ? (
                <img src={preview} alt="本次分析的照片" className="h-12 w-12 rounded-lg object-cover" />
              ) : (
                <span className="flex h-12 w-12 items-center justify-center rounded-lg bg-gray-100 text-lg" aria-hidden>
                  🧍
                </span>
              )}
              <div className="min-w-0 flex-1">
                <p className="truncate text-[13px] font-medium text-gray-800">{report.exerciseName}</p>
                <p className="text-[10px] text-gray-400">
                  {formatMonthDay(report.createdAt)} 的分析结果
                </p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setStage(preview ? "previewing" : "idle");
                  setReport(null);
                }}
                className="shrink-0 rounded-full border border-gray-200 px-2.5 py-1 text-[11px] text-gray-600 hover:bg-gray-50"
              >
                换一张
              </button>
            </div>

            <CorrectionResult report={report} fallbackImage={exerciseImage(report.exerciseName)} />

            <Link
              to="/"
              className="block rounded-full border border-brand-200 bg-brand-50 py-2.5 text-center text-xs font-medium text-brand-700 transition hover:bg-brand-100"
            >
              继续问教练
            </Link>
          </>
        )}

        <section className="pt-1">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-[13px] font-semibold text-gray-800">历史记录</h2>
            <span className="text-[10px] text-gray-400">最近 10 条</span>
          </div>
          <CorrectionHistory
            items={history}
            loading={historyLoading}
            activeId={activeId}
            onOpen={openHistory}
          />
        </section>
      </div>

      <Toast toast={toast} />
    </div>
  );
}
