"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";
import type { PulseStatus } from "../lib/reports";
import {
  IconChat,
  IconDocs,
  IconDrift,
  IconHome,
  IconKey,
  IconMenu,
  IconPulse,
  IconRadar,
  IconRepo,
  IconSettings,
  IconShield,
} from "./icons";

const MAIN_NAV = [
  { href: "/", label: "Overview", icon: IconHome },
  { href: "/change-radar", label: "Change Radar", icon: IconRadar },
  { href: "/drift", label: "Drift", icon: IconDrift },
  { href: "/chat", label: "AI Chat", icon: IconChat },
  { href: "/settings", label: "Settings", icon: IconSettings },
] as const;

const QUICK_LINKS = [
  { href: "/change-radar?finding_type=SECRET_IN_HISTORY_ROTATE", label: "Secrets & Config", icon: IconKey },
  { href: "/drift", label: "Service Drift", icon: IconDrift },
  { href: "/chat?new=1", label: "Start New Chat", icon: IconChat },
  { href: "https://github.com/imdadareeph/engineering-pulse", label: "GitHub Repo", icon: IconRepo, external: true },
  { href: "https://github.com/imdadareeph/engineering-pulse/blob/main/docs/architecture.md", label: "Architecture Docs", icon: IconDocs, external: true },
] as const;

function isActive(pathname: string, href: string): boolean {
  if (href === "/") {
    return pathname === "/";
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function AppShell({
  children,
  status,
  banner,
}: {
  children: ReactNode;
  status: PulseStatus;
  banner?: string | null;
}) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const chatPage = pathname.startsWith("/chat");

  return (
    <div className="app-shell">
      {banner ? (
        <p className="banner" role="status">
          {banner}
        </p>
      ) : null}
      <header className="navbar">
        <button
          className="icon-btn"
          type="button"
          aria-label={open ? "Close navigation" : "Open navigation"}
          onClick={() => setOpen((value) => !value)}
        >
          <IconMenu width={24} height={24} />
        </button>
        <Link className="brand" href="/">
          <span className="brand-mark">
            <IconPulse width={26} height={26} />
          </span>
          <span className="brand-copy">
            <span className="brand-name">Engineering Pulse</span>
            <span className="brand-sub">Local-first intelligence</span>
          </span>
        </Link>
        <nav className="nav-links" aria-label="Primary">
          {MAIN_NAV.map((item) => {
            const Icon = item.icon;
            const active = isActive(pathname, item.href);
            return (
              <Link key={item.href} className={`nav-link${active ? " active" : ""}`} href={item.href}>
                <Icon width={22} height={22} />
                {item.label === "AI Chat" ? "Chat" : item.label}
              </Link>
            );
          })}
        </nav>
        <div className="navbar-end">
          <span className={`chip ${status.connected ? "chip-complete" : "chip-new"}`}>
            {status.connected ? "Connected" : "Demo"}
          </span>
          <span className="principal-badge">
            <span className="avatar">D</span>
            <span>{status.principal}</span>
          </span>
        </div>
      </header>
      <div className="app-body">
        <div className={`sidebar-backdrop${open ? " open" : ""}`} onClick={() => setOpen(false)} />
        <aside className={`sidebar${open ? " open" : ""}`} aria-label="Sidebar">
          <div>
            <p className="sidebar-group-title">Main Navigation</p>
            {MAIN_NAV.map((item) => {
              const Icon = item.icon;
              const active = isActive(pathname, item.href);
              return (
                <Link
                  key={item.href}
                  className={`nav-row${active ? " active" : ""}`}
                  href={item.href}
                  onClick={() => setOpen(false)}
                >
                  <Icon />
                  {item.label}
                </Link>
              );
            })}
          </div>
          <div>
            <p className="sidebar-group-title">Quick Views</p>
            {QUICK_LINKS.map((item) => {
              const Icon = item.icon;
              if ("external" in item && item.external) {
                return (
                  <a
                    key={item.href}
                    className="nav-row"
                    href={item.href}
                    target="_blank"
                    rel="noreferrer"
                    onClick={() => setOpen(false)}
                  >
                    <Icon />
                    {item.label}
                  </a>
                );
              }
              return (
                <Link key={item.href} className="nav-row" href={item.href} onClick={() => setOpen(false)}>
                  <Icon />
                  {item.label}
                </Link>
              );
            })}
          </div>
        </aside>
        <div className="app-main">
          <div className={chatPage ? "page-chat" : "page"}>{children}</div>
          {chatPage ? <ChatFooter /> : <Footer />}
        </div>
      </div>
    </div>
  );
}

function ChatFooter() {
  return (
    <footer className="footer footer-compact">
      <span>Engineering Pulse · local evidence</span>
      <Link href="/">Overview</Link>
      <Link href="/change-radar">Change Radar</Link>
      <Link href="/drift">Drift</Link>
      <Link href="/chat">Chat</Link>
      <Link href="/settings">Settings</Link>
      <a href="https://github.com/imdadareeph/engineering-pulse">GitHub Repo</a>
    </footer>
  );
}

function Footer() {
  return (
    <footer className="footer">
      <div className="footer-grid">
        <div>
          <h3 className="text-h3">Engineering Pulse</h3>
          <p>
            Local-first engineering intelligence for Git, Jira, Confluence, and configuration. Evidence stays on
            this machine, and access lists decide what each person can see.
          </p>
          <p className="muted">Session principal: demo-user · API on 127.0.0.1:8080</p>
        </div>
        <div>
          <h3 className="text-h3">Navigation</h3>
          <ul>
            <li>
              <Link href="/">Overview</Link>
            </li>
            <li>
              <Link href="/change-radar">Change Radar</Link>
            </li>
            <li>
              <Link href="/drift">Drift</Link>
            </li>
            <li>
              <Link href="/chat">Chat</Link>
            </li>
            <li>
              <Link href="/settings">Settings</Link>
            </li>
          </ul>
        </div>
        <div>
          <h3 className="text-h3">Resources</h3>
          <ul>
            <li>
              <a href="https://github.com/imdadareeph/engineering-pulse">
                <IconRepo width={18} height={18} />
                GitHub Repo
              </a>
            </li>
            <li>
              <a href="https://github.com/imdadareeph/engineering-pulse/blob/main/docs/architecture.md">
                <IconDocs width={18} height={18} />
                Architecture Docs
              </a>
            </li>
            <li>
              <a href="https://github.com/imdadareeph/engineering-pulse/blob/main/SECURITY.md">
                <IconShield width={18} height={18} />
                Security & Threat Model
              </a>
            </li>
            <li>
              <a href="https://github.com/imdadareeph/engineering-pulse/blob/main/LICENSE">MIT License</a>
            </li>
          </ul>
        </div>
      </div>
    </footer>
  );
}
