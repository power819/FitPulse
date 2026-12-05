/**
 * AI 教练对话页 — 用户端页面 1
 * Issue #8 / #15（张智轩）
 *
 * - 顶部：教练头像 + 在线状态 + 新建会话
 * - 消息区：文本气泡 / 结构化卡片 / 图片气泡 / 工具调用胶囊
 * - 快捷区：三个预置提问（填入输入框，不直接发送）
 * - 输入区：自增高输入框 + 拍照 + 发送
 * - 状态机：thinking → tool_call → text → done | error，支持重试
 */
import { useEffect, useRef, useState } from "react";
import type { ChatImage } from "../types";
import { prepareImage } from "../services/image";
import { dataSource } from "../services/dataSource";
import { useChat } from "../context/ChatContext";
import { useToast } from "../hooks/useToast";
import MessageList from "../components/chat/MessageList";
import ChatInput from "../components/chat/ChatInput";
import QuickActions from "../components/chat/QuickActions";
import Toast from "../components/common/Toast";
import Icon from "../components/common/Icon";

export default function ChatPage() {
  const { messages, streamingId, send, retry, reset } = useChat();
  const [text, setText] = useState("");
  const [pending, setPending] = useState<ChatImage[]>([]);
  const [uploading, setUploading] = useState(false);
  const [preview, setPreview] = useState<string | null>(null);
  const { toast, show } = useToast();
  const objectUrls = useRef<string[]>([]);

  useEffect(() => {
    const urls = objectUrls.current;
    return () => urls.forEach((url) => URL.revokeObjectURL(url));
  }, []);

  const addFiles = async (files: File[]) => {
    for (const file of files) {
      try {
        const prepared = await prepareImage(file);
        objectUrls.current.push(prepared.previewUrl);
        setPending((prev) => [
          ...prev,
          {
            id: `img-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
            url: prepared.previewUrl,
            name: prepared.name,
            blob: prepared.blob,
          },
        ]);
      } catch (error) {
        show(error instanceof Error ? error.message : "图片处理失败", "error");
      }
    }
  };

  const handleSend = async () => {
    if (streamingId || uploading) return;
    setUploading(true);
    try {
      // 先上传拿 URL，再发起对话，避免模型拿到本地 objectURL（§5.3.3）
      const uploaded = await Promise.all(
        pending.map(async (img) => {
          if (!img.blob) return img;
          const url = await dataSource.uploadImage(img.blob);
          objectUrls.current.push(url);
          return { ...img, url };
        })
      );
      send(text, uploaded);
      setText("");
      setPending([]);
    } catch (error) {
      show(error instanceof Error ? error.message : "图片上传失败，请重试", "error");
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="page-container flex h-[100dvh] flex-col bg-gray-50 pb-[64px]">
      <header className="sticky top-0 z-20 bg-gradient-to-r from-brand-500 to-brand-400 px-4 pb-3 pt-4 text-white shadow-sm">
        <div className="flex items-center gap-3">
          <div className="relative">
            <div className="flex h-10 w-10 items-center justify-center rounded-full bg-white/20 text-xl" aria-hidden>
              🏋️
            </div>
            <span className="absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full border-2 border-brand-500 bg-green-400" />
          </div>
          <div className="min-w-0">
            <h1 className="truncate text-[15px] font-semibold leading-tight">FitPulse 智能教练</h1>
            <p className="text-[11px] text-white/80">在线 · 随时问动作、排计划、看姿势</p>
          </div>
          <button
            type="button"
            onClick={reset}
            aria-label="新建会话"
            className="ml-auto flex h-9 w-9 items-center justify-center rounded-full bg-white/15 text-white transition hover:bg-white/25 focus:outline-none focus:ring-2 focus:ring-white/60"
          >
            <Icon name="plus" className="h-4 w-4" />
          </button>
        </div>
      </header>

      <MessageList
        messages={messages}
        streamingId={streamingId}
        onRetry={retry}
        onAsk={(prompt) => setText(prompt)}
        onOpenImage={setPreview}
      />

      <div className="shrink-0 bg-white">
        <QuickActions onPick={setText} disabled={Boolean(streamingId)} />
        <ChatInput
          text={text}
          onTextChange={setText}
          images={pending}
          onAddFiles={addFiles}
          onRemoveImage={(id) => setPending((prev) => prev.filter((img) => img.id !== id))}
          onSend={handleSend}
          busy={Boolean(streamingId) || uploading}
        />
      </div>

      <Toast toast={toast} />

      {preview && (
        <div
          className="fixed inset-0 z-[70] flex items-center justify-center bg-black/90 p-4"
          role="dialog"
          aria-modal="true"
          aria-label="查看大图"
          onClick={() => setPreview(null)}
        >
          <button
            type="button"
            onClick={() => setPreview(null)}
            aria-label="关闭"
            className="absolute right-4 top-4 flex h-10 w-10 items-center justify-center rounded-full bg-white/15 text-white"
          >
            <Icon name="close" />
          </button>
          <img src={preview} alt="你上传的动作照片" className="max-h-full max-w-full object-contain" />
        </div>
      )}
    </div>
  );
}
