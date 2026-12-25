import { demoDrift, demoRadar, type DriftReport, type RadarBriefing } from "./reports";

export const CHAT_TYPES = [
  "Research",
  "Repo Details",
  "Deployment Details",
  "Change Radar",
  "Drift",
] as const;

export type ChatType = (typeof CHAT_TYPES)[number];

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  evidence?: string[];
  createdAt: string;
};

export type ChatThread = {
  id: string;
  title: string;
  type: ChatType;
  createdAt: string;
  updatedAt: string;
  messages: ChatMessage[];
};

export const STORAGE_KEY = "engineering-pulse.chats.v1";

export const STARTER_PROMPTS: Record<ChatType, string[]> = {
  Research: [
    "What changed across Git, Jira, and Confluence in the last 30 days?",
    "Summarize the highest-risk findings with evidence.",
  ],
  "Repo Details": [
    "What is the current shared-library version in payments-service and ledger-service?",
    "Show the payments-service commits tied to ENG-1024.",
  ],
  "Deployment Details": [
    "Which configuration keys changed in payments-service?",
    "Did spring.endpoint or datasource settings change?",
  ],
  "Change Radar": [
    "Open the latest Change Radar briefing.",
    "Which Jira issues correlate with recent commits?",
  ],
  Drift: [
    "Where does ledger-service drift from payments-service?",
    "Which dependency upgrades were missed?",
  ],
};

function isoDaysAgo(days: number, hours = 0): string {
  const date = new Date();
  date.setDate(date.getDate() - days);
  date.setHours(date.getHours() - hours);
  return date.toISOString();
}

function message(
  id: string,
  role: "user" | "assistant",
  content: string,
  createdAt: string,
  evidence?: string[],
): ChatMessage {
  return { id, role, content, createdAt, evidence };
}

export function seedChats(): ChatThread[] {
  return [
    {
      id: "seed-research",
      title: "30-day engineering research",
      type: "Research",
      createdAt: isoDaysAgo(4),
      updatedAt: isoDaysAgo(4, -1),
      messages: [
        message(
          "seed-research-u1",
          "user",
          "What changed across Git, Jira, and config in the last 30 days?",
          isoDaysAgo(4),
        ),
        message(
          "seed-research-a1",
          "assistant",
          "In the last 30 days the demo org recorded 4 payments-service commits. ENG-1024 tracks the shared-library upgrade to 3.0.0, reviewed in PR-342. Configuration also moved: spring.datasource.password changed, and spring.endpoint plus spring.datasource.pool-size were added. A SECRET_IN_HISTORY_ROTATE finding says a secret pattern is still in Git history and the credential should be rotated. The value itself is not stored.",
          isoDaysAgo(4, -1),
          ["jira://ENG-1024", "git://payments-service/pom.xml", "git://payments-service/src/main/resources/application.yml"],
        ),
      ],
    },
    {
      id: "seed-repo",
      title: "payments-service repository notes",
      type: "Repo Details",
      createdAt: isoDaysAgo(3),
      updatedAt: isoDaysAgo(3, -2),
      messages: [
        message(
          "seed-repo-u1",
          "user",
          "Compare payments-service and ledger-service for com.example:shared-library.",
          isoDaysAgo(3),
        ),
        message(
          "seed-repo-a1",
          "assistant",
          "payments-service moved com.example:shared-library from 2.4.0 to 3.0.0 in the ENG-1024 commit. ledger-service is still on 2.4.0, so the two repositories disagree. Evidence lives in each pom.xml.",
          isoDaysAgo(3, -2),
          ["git://payments-service/pom.xml", "git://ledger-service/pom.xml"],
        ),
      ],
    },
    {
      id: "seed-deploy",
      title: "payments deployment config",
      type: "Deployment Details",
      createdAt: isoDaysAgo(2),
      updatedAt: isoDaysAgo(2, -1),
      messages: [
        message(
          "seed-deploy-u1",
          "user",
          "Which deployment settings changed for payments-service?",
          isoDaysAgo(2),
        ),
        message(
          "seed-deploy-a1",
          "assistant",
          "application.yml now includes spring.endpoint and spring.datasource.pool-size. spring.datasource.password also changed. application-prod.yml sets a production endpoint. These are configuration changes, not a stored secret value. If a credential was ever committed, rotate it because history still holds the pattern.",
          isoDaysAgo(2, -1),
          ["git://payments-service/src/main/resources/application.yml", "git://payments-service/src/main/resources/application-prod.yml"],
        ),
      ],
    },
    {
      id: "seed-radar",
      title: "Change Radar: ENG-1024",
      type: "Change Radar",
      createdAt: isoDaysAgo(1),
      updatedAt: isoDaysAgo(1, -3),
      messages: [
        message("seed-radar-u1", "user", "Show the Change Radar links for ENG-1024.", isoDaysAgo(1)),
        message(
          "seed-radar-a1",
          "assistant",
          "ENG-1024 correlates with the payments-service commit that upgraded shared-library, reviewed in PR-342. Change Radar also lists SECRET_IN_HISTORY_ROTATE, CONFIG_ENDPOINT_CHANGED, and DEPENDENCY_VERSION_INCONSISTENT. Restricted issues such as ENG-7777 stay hidden for demo-user.",
          isoDaysAgo(1, -3),
          ["jira://ENG-1024", "git://payments-service"],
        ),
      ],
    },
    {
      id: "seed-drift",
      title: "Ledger drift follow-up",
      type: "Drift",
      createdAt: isoDaysAgo(0, 5),
      updatedAt: isoDaysAgo(0, 4),
      messages: [
        message("seed-drift-u1", "user", "Did ledger-service miss the shared-library upgrade?", isoDaysAgo(0, 5)),
        message(
          "seed-drift-a1",
          "assistant",
          "Yes. Drift reports DEPENDENCY_VERSION_INCONSISTENT and DEPENDENCY_UPGRADE_MISSED for com.example:shared-library: ledger-service is on 2.4.0 while payments-service is on 3.0.0. The upgrade commit is tied to ENG-1024 and PR-342.",
          isoDaysAgo(0, 4),
          ["git://ledger-service/pom.xml", "jira://ENG-1024"],
        ),
      ],
    },
  ];
}

export function relativeTime(iso: string): string {
  const delta = Date.now() - new Date(iso).getTime();
  const minutes = Math.max(1, Math.round(delta / 60000));
  if (minutes < 60) {
    return `${minutes}m ago`;
  }
  const hours = Math.round(minutes / 60);
  if (hours < 24) {
    return `${hours}h ago`;
  }
  const days = Math.round(hours / 24);
  return `${days}d ago`;
}

export function chatMatches(thread: ChatThread, query: string, typeFilter: ChatType | "All"): boolean {
  if (typeFilter !== "All" && thread.type !== typeFilter) {
    return false;
  }
  const needle = query.trim().toLowerCase();
  if (!needle) {
    return true;
  }
  if (thread.title.toLowerCase().includes(needle) || thread.type.toLowerCase().includes(needle)) {
    return true;
  }
  return thread.messages.some((item) => item.content.toLowerCase().includes(needle));
}

function includesAny(text: string, terms: string[]): boolean {
  return terms.some((term) => text.includes(term));
}

export function groundedReply(
  prompt: string,
  chatType: ChatType,
  radar: RadarBriefing,
  drift: DriftReport,
): { content: string; evidence: string[] } {
  const text = prompt.toLowerCase();
  const radarEvidence = radar.evidence_references ?? [];
  const driftEvidence = drift.evidence_references ?? [];
  const findings = radar.findings ?? [];
  const driftFindings = drift.findings ?? [];

  if (includesAny(text, ["secret", "rotate", "credential", "history"])) {
    const secret = radar.secret_exposure?.[0];
    return {
      content: `${secret?.title ?? "A secret pattern was found in Git history."} Severity is ${secret?.severity ?? "critical"}. Engineering Pulse stores the rule, location, and a hash — never the secret value. Rotate the credential, then confirm the finding on Change Radar.`,
      evidence: radarEvidence.filter((uri) => uri.includes("application.yml") || uri.includes("payments-service")).slice(0, 3),
    };
  }

  if (includesAny(text, ["eng-1024", "jira", "pr-342", "correlat"])) {
    const link = radar.jira_correlation?.[0];
    return {
      content: link
        ? `${link.jira_key} is linked to revision ${link.revision.slice(0, 12)}${link.pull_request ? ` and ${link.pull_request}` : ""}. That work upgraded com.example:shared-library on payments-service. Restricted tickets stay out of this view.`
        : "Change Radar did not return a Jira correlation for this window. Try a 30-day window with no repository filter.",
      evidence: ["jira://ENG-1024", ...radarEvidence].slice(0, 4),
    };
  }

  if (includesAny(text, ["ledger", "drift", "missed", "inconsistent", "2.4.0", "3.0.0", "shared-library", "shared library"])) {
    const finding = driftFindings[0];
    return {
      content: finding
        ? `${finding.title}. ${finding.description} payments-service is the repository that moved first; ledger-service is the one to check next.`
        : drift.summary ?? "Drift compares dependency and config declarations across repositories.",
      evidence: driftEvidence.slice(0, 4),
    };
  }

  if (includesAny(text, ["config", "endpoint", "password", "pool", "deploy", "application.yml"])) {
    const changes = radar.configuration_changes ?? [];
    const lines = changes
      .slice(0, 5)
      .map((change) => `${change.path} · ${change.key_path} · ${change.change_type}`)
      .join("\n");
    return {
      content: lines
        ? `Configuration changes in this window:\n${lines}\nRaw secret values are not shown. Rotate any credential that appeared in history.`
        : "No configuration changes were listed for this window.",
      evidence: radarEvidence.filter((uri) => uri.includes("yml") || uri.includes("properties")).slice(0, 4),
    };
  }

  if (chatType === "Change Radar" || includesAny(text, ["radar", "briefing", "changed", "30 day", "summary"])) {
    const findingLines = findings
      .slice(0, 5)
      .map((finding) => `${finding.finding_type}: ${finding.title}${finding.repository ? ` (${finding.repository})` : ""}`)
      .join("\n");
    return {
      content: `${radar.summary ?? "Change Radar is ready."}\n\n${radar.change_count ?? 0} commits in the window.\n${findingLines}`,
      evidence: radarEvidence.slice(0, 4),
    };
  }

  if (chatType === "Drift") {
    return {
      content: `${drift.summary ?? "Drift report is ready."}\n\n${driftFindings
        .slice(0, 4)
        .map((finding) => `${finding.finding_type}: ${finding.title}`)
        .join("\n")}`,
      evidence: driftEvidence.slice(0, 4),
    };
  }

  if (chatType === "Repo Details") {
    return {
      content:
        "payments-service is the active demo repository. It upgraded com.example:shared-library to 3.0.0 under ENG-1024. ledger-service remains on 2.4.0. Ask about a path, coordinate, or Jira key for a tighter answer.",
      evidence: ["git://payments-service/pom.xml", "git://ledger-service/pom.xml"],
    };
  }

  if (chatType === "Deployment Details") {
    return {
      content:
        "Deployment-facing config for payments-service lives in application.yml and application-prod.yml. Watch spring.endpoint, spring.datasource.pool-size, and password-key changes. Pair those with the SECRET_IN_HISTORY_ROTATE finding before you ship.",
      evidence: ["git://payments-service/src/main/resources/application.yml"],
    };
  }

  return {
    content: `${radar.summary ?? demoRadar().summary}\n\n${drift.summary ?? demoDrift().summary}`,
    evidence: [...radarEvidence, ...driftEvidence].slice(0, 4),
  };
}

export function newId(prefix: string): string {
  return `${prefix}-${Math.random().toString(36).slice(2, 10)}-${Date.now().toString(36)}`;
}
