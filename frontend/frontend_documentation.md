# AI-Powered News Intelligence Chatbot: Frontend Documentation

> **Stack:** React 19 | TypeScript 5.7 | Vite 6 | Tailwind CSS v4 | SSE Streaming  
> **Directory:** `frontend/`

---

## Table of Contents
1. [Implementation Approach & Design Principles](#1-implementation-approach--design-principles)
2. [Tech Stack](#2-tech-stack)
3. [Directory Structure](#3-directory-structure)
4. [Architecture & Workflow Diagrams](#4-architecture--workflow-diagrams)
   - [Component & Data-Flow Architecture](#component--data-flow-architecture)
   - [Streaming Chat Sequence](#streaming-chat-sequence)
   - [Trending News & "Ask AI" Sequence](#trending-news--ask-ai-sequence)
5. [Workflow Call Matrix (Which File Calls Which)](#5-workflow-call-matrix-which-file-calls-which)
6. [State, Hooks & Service Contracts](#6-state-hooks--service-contracts)
7. [Environment Variables, Build & Verification](#7-environment-variables-build--verification)

---

## 1. Implementation Approach & Design Principles

The frontend is built as a lightweight Single-Page Application (SPA) using a **3-tier separation of concerns**:

1. **UI Components & Pages (`src/pages/`, `src/components/`):** Presentational React components that receive state and callbacks via props. They never call backend APIs directly.
2. **Custom State Hooks (`src/hooks/`):** Encapsulate feature state (`useChat`, `useTrendingNews`, `useCategories`), request deduplication/debouncing, SSE stream accumulation, and optimistic updates.
3. **API & Storage Services (`src/services/`):** Typed network adapters (`axios` for REST, native `fetch` `ReadableStream` for SSE) and `localStorage` persistence.

### Key Architectural Decisions
- **Tab-Based View Switching Without Heavy Routing:** `App.tsx` manages `activeTab` (`"chat" | "trending"`) instead of introducing React Router overhead, keeping transitions instant and letting "Ask AI" from a Trending card jump straight into a new Chat thread.
- **Dual-Layer Chat History:** Session summaries (`id`, `title`, `lastUpdated`) are cached in browser `localStorage` (`news_intelligence_chat_sessions`) for instant sidebar rendering, while full message threads are fetched from PostgreSQL (`GET /api/chat/history/{session_id}`) on selection and deleted from both stores on removal.
- **Token-by-Token SSE Streaming:** Chat uses `fetch` + `TextDecoder` in `chatService.ts` to parse `data: {...}` frames incrementally instead of waiting for the full Gemini response.
- **Inline Citation Badges:** `ChatMessage.tsx` customizes `react-markdown` anchor rendering so trailing `[↗](URL)` links produced by the RAG prompt render as clean external-link arrow pills.
- **Resilient Race-Condition Prevention:** `useTrendingNews.ts` uses an incrementing `requestIdRef` counter and `250ms` search debouncing so stale responses never overwrite newer filter/page selections.
- **Theme Persistence:** Light/dark mode toggles the `dark` class on `document.documentElement` and persists under `news_intelligence_theme` in `localStorage`.

---

## 2. Tech Stack

| Category | Technology / Package | Purpose |
| :--- | :--- | :--- |
| **UI Framework** | `react` (`^19.0.0`), `react-dom` (`^19.0.0`) | Component rendering & hooks |
| **Language** | `typescript` (`^5.7.3`) | Static typing (`tsconfig.app.json`) |
| **Build Tool** | `vite` (`^6.1.0`), `@vitejs/plugin-react` | Dev server (port `5173`) & production bundling |
| **Styling** | `tailwindcss` (`^4.0.6`), `@tailwindcss/vite` | Utility-first styling & `dark:` theme variants |
| **HTTP & Streaming** | `axios` (`^1.7.9`), Fetch `ReadableStream` | REST calls (Axios) & SSE token stream parsing (Fetch) |
| **Markdown** | `react-markdown` (`^9.0.3`), `remark-gfm` (`^4.0.0`) | Safe GFM markdown & custom `[↗](URL)` badge links |
| **Icons** | `lucide-react` (`^0.475.0`) | Consistent UI iconography |

---

## 3. Directory Structure

```text
frontend/
├── index.html                                 # Root HTML shell (#root)
├── package.json                               # Scripts (dev, build, preview) & dependencies
├── vite.config.ts                             # Vite + React + Tailwind v4 configuration
├── tsconfig.json / tsconfig.app.json          # TypeScript compiler settings (includes vite/client)
└── src/
    ├── main.tsx                               # Mounts <App /> into #root
    ├── App.tsx                                # Root coordinator: state, hooks, shortcuts, page routing
    ├── index.css                              # Tailwind CSS v4 imports & theme styles
    ├── vite-env.d.ts                          # Vite ImportMetaEnv (VITE_API_BASE_URL) declarations
    │
    ├── pages/
    │   ├── ChatPage.tsx                       # Composes ChatWindow + ChatInput
    │   └── TrendingPage.tsx                   # Wraps TrendingNews view
    │
    ├── components/
    │   ├── layout/
    │   │   ├── Sidebar.tsx                    # View switcher, chat sessions, Trigger Ingest/Cleanup buttons
    │   │   ├── MainLayout.tsx                 # Header bar, ConnectionStatusBadge, theme toggle, AdminActionBanner
    │   │   └── ConnectionStatusBadge.tsx      # 30s health polling badge & Postgres/Qdrant popover
    │   ├── chat/
    │   │   ├── WelcomeScreen.tsx              # Empty-state UI & suggested query cards
    │   │   ├── ChatWindow.tsx                 # Auto-scrolling message list & TypingIndicator
    │   │   ├── ChatMessage.tsx                # User/assistant bubbles, Markdown renderer, copy button, SourceList
    │   │   ├── ChatInput.tsx                  # Auto-resizing textarea (Enter to send, Shift+Enter newline)
    │   │   ├── SourceList.tsx                 # Optional expandable source citation cards
    │   │   └── TypingIndicator.tsx            # Loading indicator before first streamed token
    │   ├── trending/
    │   │   └── TrendingNews.tsx               # Category pills, search bar, 8/page article cards, pagination, Ask AI
    │   └── admin/
    │       └── AdminActionBanner.tsx          # Collapsible status/metrics banner for ingest & cleanup results
    │
    ├── hooks/
    │   ├── useChat.ts                         # Messages, SSE streaming, session list & history load/delete
    │   ├── useTrendingNews.ts                 # Paginated trending articles, category filter, debounced search
    │   └── useCategories.ts                   # Loads active feed categories on mount
    │
    ├── services/
    │   ├── chatService.ts                     # POST /api/chat (Axios) & POST /api/chat/stream (Fetch SSE)
    │   ├── historyService.ts                  # GET/DELETE /api/chat/history/{id} + localStorage session cache
    │   ├── newsService.ts                     # GET /api/news, /api/news/trending, /api/news/categories
    │   ├── adminService.ts                    # POST /api/admin/trigger-ingest & /trigger-cleanup
    │   └── healthService.ts                   # GET /api/health (5s timeout)
    │
    ├── types/
    │   ├── chat.ts                            # ChatMessage, ChatSession, SourceCitation, TrendingArticle, PaginatedTrendingResponse
    │   ├── admin.ts                           # IngestionStats, TriggerIngestResponse, CleanupResult, AdminActionFeedback
    │   └── health.ts                          # HealthResponse, DependencyCheck
    │
    └── utils/
        └── formatdate.ts                      # Formats ISO timestamps into "Mon DD, YYYY"
```

---

## 4. Architecture & Workflow Diagrams

### Component & Data-Flow Architecture

```mermaid
flowchart TD
    MAIN["main.tsx"] --> APP["App.tsx (Root Coordinator)"]

    APP --> HOOK1["useChat()"]
    APP --> HOOK2["useTrendingNews(activeTab === 'trending')"]
    APP --> HOOK3["useCategories()"]

    APP --> SIDEBAR["Sidebar.tsx"]
    APP --> LAYOUT["MainLayout.tsx"]

    LAYOUT --> BADGE["ConnectionStatusBadge.tsx"]
    LAYOUT --> BANNER["AdminActionBanner.tsx"]
    LAYOUT --> CHATPAGE["ChatPage.tsx"]
    LAYOUT --> TRENDPAGE["TrendingPage.tsx"]

    CHATPAGE --> CHATWIN["ChatWindow.tsx"]
    CHATPAGE --> CHATIN["ChatInput.tsx"]
    CHATWIN --> WELCOME["WelcomeScreen.tsx"]
    CHATWIN --> CHATMSG["ChatMessage.tsx"]
    CHATWIN --> TYPING["TypingIndicator.tsx"]
    CHATMSG --> SOURCES["SourceList.tsx"]

    TRENDPAGE --> TRENDCOMP["TrendingNews.tsx"]

    HOOK1 --> SVC_CHAT["chatService.ts"]
    HOOK1 --> SVC_HIST["historyService.ts"]
    HOOK2 --> SVC_NEWS["newsService.ts"]
    HOOK3 --> SVC_NEWS
    APP --> SVC_ADMIN["adminService.ts"]
    BADGE --> SVC_HEALTH["healthService.ts"]

    SVC_CHAT -->|POST /api/chat/stream| API["FastAPI Backend (:8000)"]
    SVC_HIST -->|GET/DELETE /api/chat/history| API
    SVC_NEWS -->|GET /api/news/*| API
    SVC_ADMIN -->|POST /api/admin/*| API
    SVC_HEALTH -->|GET /api/health| API
```

### Streaming Chat Sequence

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Input as ChatInput.tsx / WelcomeScreen.tsx
    participant Hook as useChat.ts
    participant Svc as chatService.ts
    participant API as Backend (/api/chat/stream)
    participant Hist as historyService.ts
    participant UI as ChatWindow.tsx & ChatMessage.tsx

    User->>Input: Submit prompt (Enter / click card)
    Input->>Hook: sendMessage(text, forceNewSession)
    Hook->>UI: Append user ChatMessage & set loading=true
    Hook->>Svc: streamChatMessage(cleanText, sessionId, topK=4, callbacks)
    Svc->>API: POST /api/chat/stream (Accept: text/event-stream)

    API-->>Svc: data: {"session_id": "..."}
    Svc->>Hook: callbacks.onSessionId(sessionId)
    Hook->>Hist: persistSessions(updated) -> localStorage

    loop For each token chunk
        API-->>Svc: data: {"token": "..."}
        Svc->>Hook: callbacks.onToken(token)
        Hook->>UI: Create/append assistant message content live
    end

    API-->>Svc: data: {"sources": [...]} & [DONE]
    Svc->>Hook: callbacks.onSources(sources)
    Hook->>UI: setLoading(false)
```

### Trending News & "Ask AI" Sequence

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Sidebar as Sidebar.tsx
    participant App as App.tsx
    participant Hook as useTrendingNews.ts
    participant Svc as newsService.ts
    participant API as Backend (/api/news/trending)
    participant Trend as TrendingNews.tsx

    User->>Sidebar: Click "Trending" tab
    Sidebar->>App: setActiveTab("trending")
    App->>Hook: isActive becomes true -> loadPage(1, search, category)
    Hook->>Svc: fetchTrendingNewsPage(1, 8, category, search)
    Svc->>API: GET /api/news/trending?page=1&page_size=8...
    API-->>Svc: PaginatedTrendingResponse
    Svc-->>Hook: Update articles, totalPages, hasNext, hasPrev
    Hook-->>Trend: Render 8 cards + pagination

    User->>Trend: Click "Ask AI" on an article card
    Trend->>App: onAskAboutArticle(prompt) -> handleAskAboutNews(prompt)
    App->>App: setActiveTab("chat")
    App->>Hook: sendMessage(prompt, forceNewSession=true)
```

---

## 5. Workflow Call Matrix (Which File Calls Which)

| Workflow | Entry Trigger | Call Chain (Exact Files & Functions) |
| :--- | :--- | :--- |
| **1. App Startup** | Browser loads page | `index.html` $\rightarrow$ `main.tsx` $\rightarrow$ `App.tsx` mounts $\rightarrow$ `useChat` (`getSavedSessions()` in `historyService.ts`), `useCategories` (`fetchNewsCategories()` in `newsService.ts`), `ConnectionStatusBadge` (`fetchHealthStatus()` in `healthService.ts`). |
| **2. Send / Stream Chat** | `ChatInput` submit or `WelcomeScreen` card click | `ChatPage.tsx` $\rightarrow$ `App.tsx` $\rightarrow$ `useChat.sendMessage()` $\rightarrow$ `chatService.streamChatMessage()` $\rightarrow$ `POST /api/chat/stream` $\rightarrow$ `ChatWindow.tsx` renders `ChatMessage.tsx` (`ReactMarkdown` + `remarkGfm`). |
| **3. Load / Delete Session** | Click session or trash icon in `Sidebar.tsx` | `Sidebar.tsx` $\rightarrow$ `App.tsx` $\rightarrow$ `useChat.selectSession()` / `deleteSession()` $\rightarrow$ `historyService.fetchChatHistory()` / `deleteChatHistory()` + `persistSessions()`. |
| **4. Trending News Browse** | Switch to Trending, filter category, type search, paginate | `Sidebar.tsx` $\rightarrow$ `App.tsx` (`activeTab="trending"`) $\rightarrow$ `useTrendingNews.ts` (250ms search debounce + `requestIdRef` race guard) $\rightarrow$ `newsService.fetchTrendingNewsPage()` $\rightarrow$ `GET /api/news/trending` $\rightarrow$ `TrendingNews.tsx` (formats dates via `utils/formatdate.ts`). |
| **5. Ask AI from News Card** | Click "Ask AI" in `TrendingNews.tsx` | `TrendingNews.tsx` (`onAskAboutArticle`) $\rightarrow$ `TrendingPage.tsx` $\rightarrow$ `App.handleAskAboutNews()` $\rightarrow$ switches `activeTab="chat"` & calls `useChat.sendMessage(prompt, true)`. |
| **6. Admin Ingest / Cleanup** | Click "Trigger Ingestion" or "30-Day Cleanup" in `Sidebar.tsx` | `Sidebar.tsx` $\rightarrow$ `App.handleRunAdminAction()` $\rightarrow$ `adminService.triggerManualIngestion()` / `triggerManualCleanup()` $\rightarrow$ `AdminActionBanner.tsx` (inside `MainLayout.tsx`) displays stats, tokens used, and raw JSON toggle. |
| **7. Health Check Polling** | Every `30s` or click Refresh | `MainLayout.tsx` $\rightarrow$ `ConnectionStatusBadge.tsx` $\rightarrow$ `healthService.fetchHealthStatus()` $\rightarrow$ `GET /api/health` $\rightarrow$ shows Backend API, PostgreSQL, and Qdrant status. |

---

## 6. State, Hooks & Service Contracts

### Core Hooks
- **`useChat` (`src/hooks/useChat.ts`):**
  - **State:** `messages: ChatMessage[]`, `loading: boolean`, `currentSessionId: string | null`, `sessions: ChatSession[]`.
  - **Key Methods:** `sendMessage(text, forceNewSession)`, `startNewChat()`, `selectSession(sessionId)`, `deleteSession(sessionId)`.
  - Calls `streamChatMessage(..., topK=4)` and manages live message creation (`assistantMessageId`) on the first `onToken` event.
- **`useTrendingNews` (`src/hooks/useTrendingNews.ts`):**
  - **State:** `articles` (`PAGE_SIZE = 8`), `page`, `totalItems`, `totalPages`, `hasNext`, `hasPrev`, `search`, `selectedCategory` (`"All"`), `loading`, `error`.
  - **Behavior:** Only fetches when `isActive` (`activeTab === "trending"`) is true. Resets to page `1` on category or search change.
- **`useCategories` (`src/hooks/useCategories.ts`):**
  - Initializes with `DEFAULT_NEWS_CATEGORIES` and refreshes from `GET /api/news/categories` on mount.

### Service Base URL Resolution
All service modules (`chatService.ts`, `historyService.ts`, `newsService.ts`, `adminService.ts`, `healthService.ts`) resolve the backend URL via:
```ts
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";
```
Type safety for `import.meta.env` is declared in `src/vite-env.d.ts` and enabled in `tsconfig.app.json` via `"types": ["vite/client"]`.

---

## 7. Environment Variables, Build & Verification

### Environment (`frontend/.env`)
```env
VITE_API_BASE_URL=http://127.0.0.1:8000
```

### Commands (Run from `frontend/`)
```bash
# Install dependencies
npm install

# Start Vite dev server (http://localhost:5173)
npm run dev

# Type-check & build production bundle (dist/)
npx tsc -b --noEmit
npm run build

# Preview production bundle locally
npm run preview
```
