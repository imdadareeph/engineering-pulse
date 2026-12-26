export const FINDING_TYPES = [
  "DEPENDENCY_VERSION_INCONSISTENT",
  "DEPENDENCY_UPGRADE_MISSED",
  "CONFIG_KEY_MISSING_IN_ENV",
  "CONFIG_DRIFT_UNTICKETED",
  "CONFIG_ENDPOINT_CHANGED",
  "DEPENDENCY_VERSION_CHANGED",
  "SECRET_IN_HISTORY_ROTATE",
  "COMMIT_WITHOUT_JIRA",
] as const;

export const DRIFT_TYPES = [
  "DEPENDENCY_VERSION_INCONSISTENT",
  "DEPENDENCY_UPGRADE_MISSED",
  "CONFIG_KEY_MISSING_IN_ENV",
  "CONFIG_DRIFT_UNTICKETED",
] as const;

export type Search = Record<string, string | string[] | undefined>;

export type RadarFinding = {
  finding_type: string;
  title: string;
  repository?: string;
};

export type RadarBriefing = {
  summary?: string;
  detail?: string;
  change_count?: number;
  window?: { label?: string; start?: string; end?: string };
  jira_correlation?: { jira_key: string; revision: string; pull_request?: string }[];
  configuration_changes?: { path: string; key_path: string; change_type: string }[];
  secret_exposure?: { severity: string; title: string }[];
  findings?: RadarFinding[];
  evidence_references?: string[];
  dependency_changes?: { coordinate?: string; new_version?: string; old_version?: string }[];
  model?: { provider?: string; model?: string };
};

export type DriftEvidence = { uri: string; source_type: string; resource_id: string };

export type DriftFinding = {
  id: string;
  finding_type: string;
  title: string;
  description: string;
  repository?: string;
  severity?: string;
  metadata?: {
    key_path?: string;
    environment?: string;
    present_in?: string[];
    reference_environments?: string[];
    coordinate?: string;
    current_version?: string;
    upgraded_version?: string;
  };
  evidence?: DriftEvidence[];
  correlation?: {
    jira_keys?: string[];
    confluence_pages?: string[];
    commits?: string[];
    pull_requests?: string[];
  };
};

export type DriftReport = {
  summary?: string;
  detail?: string;
  window?: { label?: string; start?: string; end?: string };
  findings?: DriftFinding[];
  evidence_references?: string[];
  model?: { provider?: string; model?: string };
};

export type PulseStatus = {
  connected: boolean;
  label: string;
  principal: string;
  llmProvider?: string;
};

const api = process.env.NEXT_PUBLIC_PULSE_API ?? "http://127.0.0.1:8080";

export function firstParam(search: Search, name: string, fallback = ""): string {
  const value = search[name];
  if (Array.isArray(value)) {
    return value[0] ?? fallback;
  }
  return value ?? fallback;
}

export function demoRadar(): RadarBriefing {
  return {
    summary:
      "Demo briefing: payments-service upgraded com.example:shared-library to 3.0.0 for ENG-1024, while ledger-service is still on 2.4.0. A secret pattern was found in Git history and should be rotated. spring.endpoint was added and spring.datasource.password changed.",
    change_count: 4,
    window: { label: "last 30 days" },
    jira_correlation: [{ jira_key: "ENG-1024", revision: "a1b2c3d4e5f67890", pull_request: "PR-342" }],
    configuration_changes: [
      { path: "src/main/resources/application.yml", key_path: "spring.datasource.password", change_type: "value_changed" },
      { path: "src/main/resources/application.yml", key_path: "spring.endpoint", change_type: "added" },
      { path: "src/main/resources/application.yml", key_path: "spring.datasource.pool-size", change_type: "added" },
    ],
    secret_exposure: [{ severity: "critical", title: "Secret pattern in Git history — rotate the credential" }],
    findings: [
      {
        finding_type: "SECRET_IN_HISTORY_ROTATE",
        title: "Secret pattern found in Git history",
        repository: "payments-service",
      },
      {
        finding_type: "DEPENDENCY_VERSION_INCONSISTENT",
        title: "com.example:shared-library versions disagree",
        repository: "payments-service",
      },
      {
        finding_type: "CONFIG_ENDPOINT_CHANGED",
        title: "spring.endpoint was added",
        repository: "payments-service",
      },
      {
        finding_type: "DEPENDENCY_VERSION_CHANGED",
        title: "com.example:shared-library moved to 3.0.0",
        repository: "payments-service",
      },
    ],
    dependency_changes: [{ coordinate: "com.example:shared-library", old_version: "2.4.0", new_version: "3.0.0" }],
    evidence_references: [
      "git://payments-service/pom.xml",
      "jira://ENG-1024",
      "git://payments-service/src/main/resources/application.yml",
    ],
  };
}

export function demoDrift(): DriftReport {
  return {
    summary:
      "ledger-service is still on com.example:shared-library 2.4.0 after payments-service upgraded to 3.0.0. Configuration keys also differ across the payments and ledger repositories.",
    window: { label: "last 30 days" },
    findings: [
      {
        id: "demo-drift-1",
        finding_type: "DEPENDENCY_VERSION_INCONSISTENT",
        title: "shared-library versions disagree",
        description: "payments-service declares 3.0.0 while ledger-service still declares 2.4.0.",
        repository: "ledger-service",
        metadata: {
          coordinate: "com.example:shared-library",
          current_version: "2.4.0",
          upgraded_version: "3.0.0",
        },
        correlation: { jira_keys: ["ENG-1024"], pull_requests: ["PR-342"], commits: ["upgrade shared library"] },
        evidence: [{ uri: "git://ledger-service/pom.xml", source_type: "git", resource_id: "ledger-service" }],
      },
      {
        id: "demo-drift-2",
        finding_type: "DEPENDENCY_UPGRADE_MISSED",
        title: "ledger-service missed the shared-library upgrade",
        description: "payments-service upgraded com.example:shared-library and ledger-service did not follow.",
        repository: "ledger-service",
        metadata: {
          coordinate: "com.example:shared-library",
          current_version: "2.4.0",
          upgraded_version: "3.0.0",
        },
        correlation: { jira_keys: ["ENG-1024"], confluence_pages: ["Payments architecture"] },
        evidence: [{ uri: "git://payments-service/pom.xml", source_type: "git", resource_id: "payments-service" }],
      },
    ],
    evidence_references: ["git://ledger-service/pom.xml", "git://payments-service/pom.xml", "jira://ENG-1024"],
  };
}

export async function loadPulseStatus(): Promise<PulseStatus> {
  const principal = "demo-user";
  try {
    const response = await fetch(`${api}/api/v1/health`, { cache: "no-store" });
    if (!response.ok) {
      return { connected: false, label: "Demo", principal };
    }
    const payload = (await response.json()) as { llm_provider?: string };
    return {
      connected: true,
      label: "Connected",
      principal,
      llmProvider: payload.llm_provider,
    };
  } catch {
    return { connected: false, label: "Demo", principal };
  }
}

export async function loadReport(
  reportType: "change_radar" | "drift",
  days: string,
  repository: string,
  findingType: string,
): Promise<Record<string, unknown>> {
  const sessionToken = process.env.PULSE_SESSION_TOKEN ?? "";
  if (!sessionToken) {
    return { detail: "PULSE_SESSION_TOKEN is required. The dashboard does not accept a principal name." };
  }
  const body: Record<string, unknown> = { report_type: reportType, days: Number(days) || 30 };
  if (repository) {
    body.repository = repository;
  }
  if (findingType) {
    body.finding_type = findingType;
  }
  const response = await fetch(`${api}/api/v1/reports/generate`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      authorization: `Bearer ${sessionToken}`,
    },
    body: JSON.stringify(body),
    cache: "no-store",
  });
  const payload = (await response.json()) as Record<string, unknown>;
  if (!response.ok) {
    return { detail: String(payload.detail ?? `The API returned ${response.status}.`) };
  }
  return payload;
}

export async function loadRadarOrDemo(
  days = "30",
  repository = "",
  findingType = "",
): Promise<{ briefing: RadarBriefing; live: boolean }> {
  try {
    const briefing = (await loadReport("change_radar", days, repository, findingType)) as RadarBriefing;
    if (briefing.detail && !briefing.summary) {
      return { briefing: { ...demoRadar(), detail: briefing.detail }, live: false };
    }
    return { briefing, live: true };
  } catch {
    return { briefing: demoRadar(), live: false };
  }
}

export async function loadDriftOrDemo(
  days = "30",
  repository = "",
  findingType = "",
): Promise<{ report: DriftReport; live: boolean }> {
  try {
    const report = (await loadReport("drift", days, repository, findingType)) as DriftReport;
    if (report.detail && !report.summary) {
      return { report: { ...demoDrift(), detail: report.detail }, live: false };
    }
    return { report, live: true };
  } catch {
    return { report: demoDrift(), live: false };
  }
}

export function formatWindow(value: string | undefined): string {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toISOString().slice(0, 10);
}

export function listOrNone(values: string[] | undefined): string {
  if (!values || values.length === 0) {
    return "none";
  }
  return values.join(", ");
}

export function findingChipClass(findingType: string): string {
  if (findingType.includes("SECRET")) {
    return "chip chip-warning";
  }
  if (findingType.includes("DRIFT") || findingType.includes("INCONSISTENT") || findingType.includes("MISSED")) {
    return "chip chip-new";
  }
  return "chip chip-active";
}
