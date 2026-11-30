import axios from "axios";
import type { ChatResponse, SourceCitation } from "../types/chat";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

export const sendChatMessage = async (
  message: string,
  sessionId: string | null = null,
  topK: number = 5
): Promise<ChatResponse> => {
  const response = await axios.post<ChatResponse>(`${API_BASE_URL}/api/chat`, {
    message,
    session_id: sessionId,
    top_k: topK,
    category: null,
  });

  return response.data;
};

export interface StreamChatCallbacks {
  onSessionId?: (sessionId: string) => void;
  onToken: (token: string) => void;
  onSources?: (sources: SourceCitation[]) => void;
}

export const streamChatMessage = async (
  message: string,
  sessionId: string | null = null,
  topK: number = 5,
  callbacks: StreamChatCallbacks
): Promise<void> => {
  const response = await fetch(`${API_BASE_URL}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify({
      message,
      session_id: sessionId,
      top_k: topK,
      category: null,
    }),
  });

  if (!response.ok || !response.body) {
    throw new Error(`Stream request failed with status ${response.status}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processLine = (rawLine: string) => {
    const line = rawLine.trim();
    if (!line.startsWith("data:")) return;

    const payloadText = line.slice(5).trim();
    if (!payloadText || payloadText === "[DONE]") return;

    try {
      const parsed = JSON.parse(payloadText) as {
        session_id?: string;
        token?: string;
        sources?: SourceCitation[];
      };

      if (parsed.session_id && callbacks.onSessionId) {
        callbacks.onSessionId(parsed.session_id);
      }
      if (typeof parsed.token === "string" && parsed.token.length > 0) {
        callbacks.onToken(parsed.token);
      }
      if (Array.isArray(parsed.sources) && callbacks.onSources) {
        callbacks.onSources(parsed.sources);
      }
    } catch {
      // Ignore malformed partial SSE frame
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";

    for (const line of lines) {
      processLine(line);
    }
  }

  if (buffer.trim()) {
    processLine(buffer);
  }
};

