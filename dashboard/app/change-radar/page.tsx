type Briefing = {
  summary?: string;
  change_count?: number;
  window?: { label?: string; start?: string; end?: string };
  jira_correlation?: { jira_key: string; revision: string; pull_request?: string }[];
  configuration_changes?: { path: string; key_path: string; change_type: string }[];
  secret_exposure?: { severity: string; title: string }[];
  detail?: string;
};

const api = process.env.NEXT_PUBLIC_PULSE_API ?? "http://127.0.0.1:8080";
const sessionToken = process.env.PULSE_SESSION_TOKEN ?? "";

async function loadBriefing(): Promise<Briefing> {
  if (!sessionToken) {
    return { detail: "PULSE_SESSION_TOKEN is required. The dashboard does not accept a principal name." };
  }
  const response = await fetch(`${api}/api/v1/reports/generate`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      authorization: `Bearer ${sessionToken}`,
    },
    body: JSON.stringify({ report_type: "change_radar", days: 30 }),
    cache: "no-store",
  });
  return (await response.json()) as Briefing;
}

export default async function ChangeRadarPage() {
  let briefing: Briefing;
  try {
    briefing = await loadBriefing();
  } catch {
    briefing = { detail: "The Engineering Pulse API is not reachable on port 8080." };
  }

  return (
    <main>
      <p className="muted">Engineering Pulse · local</p>
      <h1>Change Radar</h1>
      <p className="muted">
        {briefing.window?.label ?? "last 30 days"}
        {briefing.window?.start ? ` · ${briefing.window.start} to ${briefing.window.end}` : ""}
      </p>
      {briefing.detail ? <p>{briefing.detail}</p> : null}
      {briefing.summary ? (
        <section className="card">
          <h2>Summary</h2>
          <p>{briefing.summary}</p>
          <p>{briefing.change_count ?? 0} commits in the window.</p>
        </section>
      ) : null}
      <section className="card">
        <h2>Jira correlation</h2>
        <ul>
          {(briefing.jira_correlation ?? []).map((link) => (
            <li key={`${link.jira_key}-${link.revision}`}>
              {link.jira_key} ← {link.revision.slice(0, 12)}
              {link.pull_request ? ` via ${link.pull_request}` : ""}
            </li>
          ))}
        </ul>
      </section>
      <section className="card">
        <h2>Configuration</h2>
        <ul>
          {(briefing.configuration_changes ?? []).map((change) => (
            <li key={`${change.path}-${change.key_path}-${change.change_type}`}>
              {change.path} {change.key_path} {change.change_type}
            </li>
          ))}
        </ul>
      </section>
      <section className="card">
        <h2>Secret exposure</h2>
        <ul>
          {(briefing.secret_exposure ?? []).map((finding) => (
            <li key={finding.title} className="critical">
              {finding.severity}: {finding.title}
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}
