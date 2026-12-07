import Link from "next/link";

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

type Search = Record<string, string | string[] | undefined>;

export function firstParam(search: Search, name: string, fallback = ""): string {
  const value = search[name];
  if (Array.isArray(value)) {
    return value[0] ?? fallback;
  }
  return value ?? fallback;
}

export function Filters({
  days,
  repository,
  findingType,
  types,
}: {
  days: string;
  repository: string;
  findingType: string;
  types: readonly string[];
}) {
  return (
    <form className="filters" method="get">
      <label>
        Window
        <select name="days" defaultValue={days}>
          <option value="7">7 days</option>
          <option value="30">30 days</option>
          <option value="90">90 days</option>
        </select>
      </label>
      <label>
        Repository
        <input name="repository" defaultValue={repository} placeholder="all" />
      </label>
      <label>
        Finding type
        <select name="finding_type" defaultValue={findingType}>
          <option value="">all</option>
          {types.map((type) => (
            <option key={type} value={type}>
              {type}
            </option>
          ))}
        </select>
      </label>
      <button type="submit">Apply</button>
    </form>
  );
}

export function EvidenceList({ uris }: { uris: string[] }) {
  if (uris.length === 0) {
    return <p className="muted">No evidence links in this view.</p>;
  }
  return (
    <ul>
      {uris.map((uri) => (
        <li key={uri}>
          {uri.startsWith("http://") || uri.startsWith("https://") ? (
            <a href={uri}>{uri}</a>
          ) : (
            <code>{uri}</code>
          )}
        </li>
      ))}
    </ul>
  );
}

export function Nav({ current }: { current: "radar" | "drift" | "settings" }) {
  return (
    <p className="nav">
      <Link href="/">Overview</Link>
      {" · "}
      {current === "radar" ? <strong>Change Radar</strong> : <Link href="/change-radar">Change Radar</Link>}
      {" · "}
      {current === "drift" ? <strong>Drift</strong> : <Link href="/drift">Drift</Link>}
      {" · "}
      {current === "settings" ? <strong>Settings</strong> : <Link href="/settings">Settings</Link>}
    </p>
  );
}

export type LlmAbout = {
  llm_provider?: string;
  llm_model?: string;
  embed_provider?: string;
  embed_model?: string;
  remote_llm_enabled?: boolean;
  detail?: string;
};

export function AnswerLabel({ provider, model }: { provider?: string; model?: string }) {
  if (!provider && !model) {
    return null;
  }
  return (
    <p className="muted">
      Answer from {provider || "unknown"} · {model || "unknown"}
    </p>
  );
}

export async function loadAbout(): Promise<LlmAbout> {
  const sessionToken = process.env.PULSE_SESSION_TOKEN ?? "";
  if (!sessionToken) {
    return { detail: "PULSE_SESSION_TOKEN is required on the server. The dashboard does not put it in the browser." };
  }
  const response = await fetch(`${api}/api/v1/about`, {
    headers: { authorization: `Bearer ${sessionToken}` },
    cache: "no-store",
  });
  const payload = (await response.json()) as LlmAbout;
  if (!response.ok) {
    return { detail: String(payload.detail ?? `The API returned ${response.status}.`) };
  }
  return payload;
}

export async function RemoteBanner() {
  let about: LlmAbout = {};
  try {
    about = await loadAbout();
  } catch {
    return null;
  }
  if (!about.remote_llm_enabled) {
    return null;
  }
  return (
    <p className="banner">
      Redacted, access-filtered data leaves this Mac. Active cloud provider: {about.llm_provider}.
    </p>
  );
}

const api = process.env.NEXT_PUBLIC_PULSE_API ?? "http://127.0.0.1:8080";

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
