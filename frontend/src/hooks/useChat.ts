import { useState, useEffect, useCallback } from "react";
import { streamChatMessage } from "../services/chatService";
import {
  fetchChatHistory,
  deleteChatHistory,
  getSavedSessions,
  persistSessions,
} from "../services/historyService";
import type { ChatMessage, ChatSession } from "../types/chat";

// Bulletproof UUID generator that never fails in insecure origins or older web views
const generateUUID = (): string => {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    try {
      return crypto.randomUUID();
    } catch {
      // Fallback if randomUUID is restricted
    }
  }
  return `msg_${Date.now()}_${Math.random().toString(36).substring(2, 11)}`;
};

export function useChat() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);

  // Load saved sessions on mount
  useEffect(() => {
    setSessions(getSavedSessions());
  }, []);

  // Start a new chat
  const startNewChat = useCallback(() => {
    setMessages([]);
    setCurrentSessionId(null);
  }, []);

  // Select an existing conversation session
  const selectSession = useCallback(
    async (sessionId: string) => {
      if (loading) return;
      setCurrentSessionId(sessionId);
      setLoading(true);

      try {
        const history = await fetchChatHistory(sessionId);
        setMessages(history);
      } catch (e) {
        console.error("Failed to load session history:", e);
      } finally {
        setLoading(false);
      }
    },
    [loading]
  );

  // Delete a session (both locally and in backend DB)
  const deleteSession = useCallback(
    async (sessionId: string, e?: React.MouseEvent) => {
      if (e) e.stopPropagation();

      setSessions((prev) => {
        const updated = prev.filter((s) => s.id !== sessionId);
        persistSessions(updated);
        return updated;
      });

      if (currentSessionId === sessionId) {
        startNewChat();
      }

      try {
        await deleteChatHistory(sessionId);
      } catch (err) {
        console.warn("Could not delete chat history from server:", err);
      }
    },
    [currentSessionId, startNewChat]
  );

  // Send a message (with optional forceNewSession parameter)
  const sendMessage = useCallback(
    async (text: string, forceNewSession: boolean = false) => {
      const cleanText = text.trim();
      if (!cleanText || loading) return;

      const userMessage: ChatMessage = {
        id: generateUUID(),
        role: "user",
        content: cleanText,
        createdAt: new Date(),
      };

      const activeSessionId = forceNewSession ? null : currentSessionId;
      if (forceNewSession) {
        setCurrentSessionId(null);
        setMessages([userMessage]);
      } else {
        setMessages((prev) => [...prev, userMessage]);
      }

      setLoading(true);

      const upsertSession = (returnedSessionId: string) => {
        setCurrentSessionId(returnedSessionId);
        setSessions((prev) => {
          const exists = prev.find((s) => s.id === returnedSessionId);
          let updated: ChatSession[];
          if (!exists) {
            const newSession: ChatSession = {
              id: returnedSessionId,
              title: cleanText.slice(0, 36) + (cleanText.length > 36 ? "..." : ""),
              lastUpdated: Date.now(),
            };
            updated = [newSession, ...prev];
          } else {
            updated = prev.map((s) =>
              s.id === returnedSessionId ? { ...s, lastUpdated: Date.now() } : s
            );
          }
          persistSessions(updated);
          return updated;
        });
      };

      const assistantMessageId = generateUUID();
      let hasCreatedAssistantMessage = false;

      try {
        await streamChatMessage(cleanText, activeSessionId, 4, {
          onSessionId: (returnedSessionId) => {
            upsertSession(returnedSessionId);
          },
          onToken: (token) => {
            if (!hasCreatedAssistantMessage) {
              hasCreatedAssistantMessage = true;
              setMessages((prev) => [
                ...prev,
                {
                  id: assistantMessageId,
                  role: "assistant",
                  content: token,
                  sources: [],
                  createdAt: new Date(),
                },
              ]);
            } else {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMessageId
                    ? { ...m, content: m.content + token }
                    : m
                )
              );
            }
          },
          onSources: (sources) => {
            if (hasCreatedAssistantMessage) {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMessageId ? { ...m, sources } : m
                )
              );
            }
          },
        });

        if (!hasCreatedAssistantMessage) {
          setMessages((prev) => [
            ...prev,
            {
              id: assistantMessageId,
              role: "assistant",
              content:
                "No response was received from the server. Please check the backend logs and try again.",
              createdAt: new Date(),
            },
          ]);
        }
      } catch (error) {
        console.error("Chat API error:", error);

        setMessages((prev) => [
          ...prev,
          {
            id: generateUUID(),
            role: "assistant",
            content:
              "I could not retrieve an answer from the backend. Please ensure the FastAPI server is running (`uvicorn main:app --reload --port 8000`).",
            createdAt: new Date(),
          },
        ]);
      } finally {
        setLoading(false);
      }
    },
    [currentSessionId, loading]
  );

  return {
    messages,
    loading,
    currentSessionId,
    sessions,
    sendMessage,
    startNewChat,
    selectSession,
    deleteSession,
  };
}
