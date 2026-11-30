import React, { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { User, Bot, Copy, Check, ArrowUpRight } from "lucide-react";
import type { ChatMessage as ChatMessageType } from "../../types/chat";

interface ChatMessageProps {
  message: ChatMessageType;
}

export const ChatMessage: React.FC<ChatMessageProps> = ({ message }) => {
  const [copied, setCopied] = useState(false);
  const isUser = message.role === "user";

  const handleCopy = () => {
    navigator.clipboard.writeText(message.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  if (isUser) {
    return (
      <div className="flex items-start justify-end gap-3 text-right group">
        <div className="max-w-[85%] sm:max-w-[75%] px-4 py-3 rounded-2xl bg-blue-600 text-white rounded-tr-xs shadow-xs">
          <p className="text-sm leading-relaxed whitespace-pre-wrap">{message.content}</p>
        </div>
        <div className="w-8 h-8 rounded-full bg-slate-200 dark:bg-slate-800 border border-slate-300 dark:border-slate-700 flex items-center justify-center shrink-0 text-slate-700 dark:text-slate-200 shadow-xs">
          <User className="w-4 h-4" />
        </div>
      </div>
    );
  }

  return (
    <div className="flex items-start gap-3 text-left group">
      <div className="w-8 h-8 rounded-full bg-blue-50 dark:bg-blue-950/60 border border-blue-200 dark:border-blue-800 flex items-center justify-center shrink-0 text-blue-600 dark:text-blue-400 shadow-xs">
        <Bot className="w-4 h-4" />
      </div>

      <div className="max-w-[92%] sm:max-w-[85%] space-y-3">
        {/* Assistant Response Box */}
        <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-tl-xs text-slate-800 dark:text-slate-200 shadow-xs relative">
          <div className="prose prose-slate dark:prose-invert prose-sm max-w-none text-slate-800 dark:text-slate-200 leading-relaxed font-normal">
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
                ul: ({ children }) => <ul className="list-disc pl-4 mb-2 space-y-1">{children}</ul>,
                ol: ({ children }) => <ol className="list-decimal pl-4 mb-2 space-y-1">{children}</ol>,
                li: ({ children }) => <li className="text-slate-800 dark:text-slate-200">{children}</li>,
                strong: ({ children }) => <strong className="font-semibold text-slate-900 dark:text-slate-100">{children}</strong>,
                code: ({ children }) => (
                  <code className="bg-slate-200/70 dark:bg-slate-800 text-slate-900 dark:text-slate-100 px-1.5 py-0.5 rounded font-mono text-xs">
                    {children}
                  </code>
                ),
                a: ({ href, children }) => {
                  const text = String(children ?? "").trim();
                  const isArrowOnly = text === "↗" || text === "→" || text === "->";
                  return (
                    <a
                      href={href}
                      target="_blank"
                      rel="noopener noreferrer"
                      title="Open article in new tab"
                      aria-label="Open article in new tab"
                      className={
                        isArrowOnly
                          ? "inline-flex items-center justify-center ml-1.5 px-1.5 py-0.5 rounded-md bg-blue-50 dark:bg-blue-950/60 text-blue-600 dark:text-blue-400 hover:bg-blue-600 hover:text-white dark:hover:bg-blue-500 dark:hover:text-white border border-blue-200 dark:border-blue-800 align-baseline transition-colors no-underline"
                          : "inline-flex items-center gap-0.5 text-blue-600 dark:text-blue-400 hover:underline font-medium"
                      }
                    >
                      {isArrowOnly ? (
                        <ArrowUpRight className="w-3 h-3" />
                      ) : (
                        <>
                          <span>{children}</span>
                          <ArrowUpRight className="w-3 h-3 inline shrink-0" />
                        </>
                      )}
                    </a>
                  );
                },
              }}
            >
              {message.content}
            </ReactMarkdown>
          </div>

          <button
            onClick={handleCopy}
            className="absolute top-2.5 right-2.5 p-1 rounded-md opacity-0 group-hover:opacity-100 hover:bg-slate-200 dark:hover:bg-slate-800 text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 transition-all text-xs cursor-pointer"
            title="Copy response"
          >
            {copied ? (
              <Check className="w-3.5 h-3.5 text-emerald-600" />
            ) : (
              <Copy className="w-3.5 h-3.5" />
            )}
          </button>
        </div>
      </div>
    </div>
  );
};
