"use client";

import { FormEvent, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  IconChat,
  IconDownload,
  IconPencil,
  IconPlus,
  IconSearch,
  IconSend,
  IconTrash,
} from "../components/icons";
import {
  CHAT_TYPES,
  STARTER_PROMPTS,
  STORAGE_KEY,
  chatMatches,
  newId,
  relativeTime,
  seedChats,
  type ChatThread,
  type ChatType,
} from "../lib/chat";

function ChatWorkspace() {
  const searchParams = useSearchParams();
  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [activeId, setActiveId] = useState<string>("");
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState<ChatType | "All">("All");
  const [draft, setDraft] = useState("");
  const [composerType, setComposerType] = useState<ChatType>("Research");
  const [busy, setBusy] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newType, setNewType] = useState<ChatType>("Research");
  const [renaming, setRenaming] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [ready, setReady] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    let loaded: ChatThread[] = [];
    if (raw) {
      try {
        loaded = JSON.parse(raw) as ChatThread[];
      } catch {
        loaded = [];
      }
    }
    if (!Array.isArray(loaded) || loaded.length === 0) {
      loaded = seedChats();
    }
    setThreads(loaded);
    setActiveId(loaded[0]?.id ?? "");
    setComposerType(loaded[0]?.type ?? "Research");
    setReady(true);
    if (searchParams.get("new") === "1") {
      setModalOpen(true);
    }
  }, [searchParams]);

  useEffect(() => {
    if (!ready) {
      return;
    }
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(threads));
  }, [threads, ready]);

  const visible = useMemo(
    () =>
      [...threads]
        .filter((thread) => chatMatches(thread, query, typeFilter))
        .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)),
    [threads, query, typeFilter],
  );

  const active = threads.find((thread) => thread.id === activeId) ?? visible[0] ?? threads[0];

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [active?.messages.length, activeId]);

  function persist(next: ChatThread[], nextActive?: string) {
    setThreads(next);
    if (nextActive) {
      setActiveId(nextActive);
    }
  }

  function createChat(title: string, type: ChatType) {
    const now = new Date().toISOString();
    const thread: ChatThread = {
      id: newId("chat"),
      title: title.trim() || "Untitled chat",
      type,
      createdAt: now,
      updatedAt: now,
      messages: [],
    };
    persist([thread, ...threads], thread.id);
    setComposerType(type);
    setModalOpen(false);
    setNewTitle("");
    setQuery("");
    setTypeFilter("All");
  }

  function renameActive() {
    if (!active) {
      return;
    }
    const title = renameValue.trim();
    if (!title) {
      setRenaming(false);
      return;
    }
    persist(
      threads.map((thread) => (thread.id === active.id ? { ...thread, title, updatedAt: new Date().toISOString() } : thread)),
    );
    setRenaming(false);
  }

  function deleteChat(id: string) {
    const next = threads.filter((thread) => thread.id !== id);
    persist(next, next[0]?.id ?? "");
  }

  function clearActive() {
    if (!active) {
      return;
    }
    persist(
      threads.map((thread) =>
        thread.id === active.id ? { ...thread, messages: [], updatedAt: new Date().toISOString() } : thread,
      ),
    );
  }

  function exportActive() {
    if (!active) {
      return;
    }
    const blob = new Blob([JSON.stringify(active, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${active.title.replace(/\s+/g, "-").toLowerCase()}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  async function sendMessage(text: string) {
    const content = text.trim();
    if (!content || !active || busy) {
      return;
    }
    const now = new Date().toISOString();
    const userMessage = { id: newId("msg"), role: "user" as const, content, createdAt: now };
    const withUser = threads.map((thread) =>
      thread.id === active.id
        ? { ...thread, type: composerType, updatedAt: now, messages: [...thread.messages, userMessage] }
        : thread,
    );
    persist(withUser);
    setDraft("");
    setBusy(true);
    let reply = {
      content: "I could not reach the local briefing just now. Try Change Radar, then ask again.",
      evidence: [] as string[],
    };
    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ message: content, chatType: composerType }),
      });
      const payload = (await response.json()) as { content?: string; evidence?: string[]; detail?: string };
      if (response.ok && payload.content) {
        reply = { content: payload.content, evidence: payload.evidence ?? [] };
      } else if (payload.detail) {
        reply = { content: payload.detail, evidence: [] };
      }
    } catch {
      reply = {
        content:
          "The chat helper is offline, so here is the demo grounding: payments-service upgraded com.example:shared-library to 3.0.0 for ENG-1024, ledger-service is still on 2.4.0, and SECRET_IN_HISTORY_ROTATE asks you to rotate the credential.",
        evidence: ["jira://ENG-1024", "git://payments-service/pom.xml"],
      };
    }
    const answeredAt = new Date().toISOString();
    setThreads((current) =>
      current.map((thread) =>
        thread.id === active.id
          ? {
              ...thread,
              updatedAt: answeredAt,
              messages: [
                ...thread.messages,
                {
                  id: newId("msg"),
                  role: "assistant",
                  content: reply.content,
                  evidence: reply.evidence,
                  createdAt: answeredAt,
                },
              ],
            }
          : thread,
      ),
    );
    setBusy(false);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void sendMessage(draft);
  }

  if (!ready) {
    return <div className="empty-state" style={{ margin: 24 }}>Loading chats…</div>;
  }

  return (
    <div className="chat-workspace">
      <aside className="chat-rail">
        <button className="btn btn-primary" type="button" onClick={() => setModalOpen(true)}>
          <IconPlus width={20} height={20} />
          New Chat
        </button>
        <label className="field">
          <span className="sr-only">Search chats</span>
          <span style={{ position: "relative", display: "block" }}>
            <span style={{ position: "absolute", left: 14, top: 12, color: "#4b5563" }}>
              <IconSearch width={22} height={22} />
            </span>
            <input
              className="input"
              style={{ paddingLeft: 44 }}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search chats"
            />
          </span>
        </label>
        <div className="chip-row">
          {(["All", ...CHAT_TYPES] as const).map((type) => (
            <button
              key={type}
              className={`chip chip-filter${typeFilter === type ? " selected" : ""}`}
              type="button"
              onClick={() => setTypeFilter(type)}
            >
              {type}
            </button>
          ))}
        </div>
        <div className="chat-history">
          {visible.length === 0 ? (
            <div className="empty-state">No chats match that search. Start a new chat or clear the filters.</div>
          ) : (
            visible.map((thread) => (
              <button
                key={thread.id}
                className={`chat-item${active?.id === thread.id ? " active" : ""}`}
                type="button"
                onClick={() => {
                  setActiveId(thread.id);
                  setComposerType(thread.type);
                  setRenaming(false);
                }}
              >
                <IconChat width={24} height={24} />
                <span>
                  <span className="chat-item-title">{thread.title}</span>
                  <span className="chat-item-meta">
                    <span className="chip">{thread.type}</span>
                    <span className="muted">{relativeTime(thread.updatedAt)}</span>
                  </span>
                </span>
              </button>
            ))
          )}
        </div>
      </aside>
      <section className="chat-main">
        <header className="chat-header">
          {renaming ? (
            <input
              className="input"
              value={renameValue}
              onChange={(event) => setRenameValue(event.target.value)}
              onBlur={renameActive}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  renameActive();
                }
              }}
              autoFocus
            />
          ) : (
            <h1 className="chat-title">
              {active?.title ?? "No chat selected"}
            </h1>
          )}
          {active ? <span className="chip chip-active">{active.type}</span> : null}
          <button
            className="btn btn-ghost btn-sm"
            type="button"
            onClick={() => {
              setRenameValue(active?.title ?? "");
              setRenaming(true);
            }}
          >
            <IconPencil width={18} height={18} />
            Rename
          </button>
          <button className="btn btn-secondary btn-sm" type="button" onClick={() => setModalOpen(true)}>
            New Chat
          </button>
          <button className="btn btn-ghost btn-sm" type="button" onClick={clearActive}>
            Clear
          </button>
          <button className="btn btn-ghost btn-sm" type="button" onClick={exportActive}>
            <IconDownload width={18} height={18} />
            Export
          </button>
          {active ? (
            <button className="btn btn-destructive btn-sm" type="button" onClick={() => deleteChat(active.id)}>
              <IconTrash width={18} height={18} />
              Delete
            </button>
          ) : null}
        </header>
        <div className="chat-messages" ref={scroller}>
          {!active || active.messages.length === 0 ? (
            <div className="empty-state">
              This chat is empty. Pick a starter prompt or ask about ENG-1024, shared-library, or drift.
            </div>
          ) : (
            active.messages.map((item) => (
              <article key={item.id} className={`bubble ${item.role}`}>
                <p className="muted">{item.role === "user" ? "You" : "Engineering Pulse"}</p>
                {item.content.split("\n").map((line, index) => (
                  <p key={`${item.id}-${index}`}>{line}</p>
                ))}
                {item.evidence && item.evidence.length > 0 ? (
                  <div className="evidence-pills" style={{ marginTop: 12 }}>
                    {item.evidence.map((uri) => (
                      <span className="evidence-pill" key={uri}>
                        {uri}
                      </span>
                    ))}
                  </div>
                ) : null}
              </article>
            ))
          )}
        </div>
        <form className="composer" onSubmit={onSubmit}>
          <div className="chip-row">
            {(STARTER_PROMPTS[composerType] ?? []).map((prompt) => (
              <button key={prompt} className="chip chip-filter" type="button" onClick={() => void sendMessage(prompt)}>
                {prompt}
              </button>
            ))}
          </div>
          <div className="composer-row">
            <label className="field" style={{ minWidth: 200 }}>
              <span className="text-caption">Chat type</span>
              <select
                className="select"
                value={composerType}
                onChange={(event) => setComposerType(event.target.value as ChatType)}
              >
                {CHAT_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
            </label>
            <label className="field" style={{ flex: 1 }}>
              <span className="text-caption">Message</span>
              <textarea
                className="textarea"
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                placeholder="Ask about a repository, Jira key, config change, or drift finding"
              />
            </label>
            <button className="btn btn-primary btn-lg" type="submit" disabled={busy || !draft.trim()}>
              <IconSend width={20} height={20} />
              {busy ? "Sending" : "Send"}
            </button>
          </div>
        </form>
      </section>
      {modalOpen ? (
        <div className="modal-backdrop" role="presentation" onClick={() => setModalOpen(false)}>
          <div
            className="modal"
            role="dialog"
            aria-labelledby="new-chat-title"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 className="text-h2" id="new-chat-title">
              Start a new chat
            </h2>
            <p>Give it a name and pick a type so you can find it later.</p>
            <label className="field" style={{ marginTop: 16 }}>
              Chat name
              <input
                className="input"
                value={newTitle}
                onChange={(event) => setNewTitle(event.target.value)}
                placeholder="Ledger drift follow-up"
              />
            </label>
            <div className="chip-row" style={{ marginTop: 16 }}>
              {CHAT_TYPES.map((type) => (
                <button
                  key={type}
                  className={`chip chip-filter${newType === type ? " selected" : ""}`}
                  type="button"
                  onClick={() => setNewType(type)}
                >
                  {type}
                </button>
              ))}
            </div>
            <div className="hero-actions" style={{ marginTop: 24 }}>
              <button className="btn btn-primary" type="button" onClick={() => createChat(newTitle, newType)}>
                Create chat
              </button>
              <button className="btn btn-ghost" type="button" onClick={() => setModalOpen(false)}>
                Cancel
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default function ChatPage() {
  return (
    <Suspense fallback={<div className="empty-state" style={{ margin: 24 }}>Loading chats…</div>}>
      <ChatWorkspace />
    </Suspense>
  );
}
