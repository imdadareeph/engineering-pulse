import { AnswerLabel, EvidenceList, Filters, FINDING_TYPES, Nav, firstParam, loadReport } from "../ui";

type Briefing = {
  summary?: string;
  detail?: string;
  change_count?: number;
  window?: { label?: string; start?: string; end?: string };
  jira_correlation?: { jira_key: string; revision: string; pull_request?: string }[];
  configuration_changes?: { path: string; key_path: string; change_type: string }[];
  secret_exposure?: { severity: string; title: string }[];
  findings?: { finding_type: string; title: string; repository?: string }[];
  evidence_references?: string[];
  model?: { provider?: string; model?: string };
};

export default async function ChangeRadarPage({
  searchParams,
}: {
  searchParams: Record<string, string | string[] | undefined>;
}) {
  const days = firstParam(searchParams, "days", "30");
  const repository = firstParam(searchParams, "repository");
  const findingType = firstParam(searchParams, "finding_type");
  let briefing: Briefing;
  try {
    briefing = (await loadReport("change_radar", days, repository, findingType)) as Briefing;
  } catch {
    briefing = { detail: "The Engineering Pulse API is not reachable on port 8080." };
  }
  const findings = (briefing.findings ?? []).filter((finding) => {
    if (repository && finding.repository && finding.repository !== repository) {
      return false;
    }
    if (findingType && finding.finding_type !== findingType) {
      return false;
    }
    return true;
  });

  return (
    <main>
      <Nav current="radar" />
      <p className="muted">Engineering Pulse · local</p>
      <h1>Change Radar</h1>
      <p className="muted">
        {briefing.window?.label ?? `last ${days} days`}
        {briefing.window?.start ? ` · ${briefing.window.start} to ${briefing.window.end}` : ""}
      </p>
      <Filters days={days} repository={repository} findingType={findingType} types={FINDING_TYPES} />
      {briefing.detail ? <p>{briefing.detail}</p> : null}
      {briefing.summary ? (
        <section className="card">
          <h2>Summary</h2>
          <AnswerLabel provider={briefing.model?.provider} model={briefing.model?.model} />
          <p>{briefing.summary}</p>
          <p>{briefing.change_count ?? 0} commits in the window.</p>
        </section>
      ) : null}
      <section className="card">
        <h2>Findings</h2>
        <ul>
          {findings.map((finding) => (
            <li key={`${finding.finding_type}-${finding.title}`}>
              <code>{finding.finding_type}</code> {finding.repository ? `${finding.repository}: ` : ""}
              {finding.title}
            </li>
          ))}
        </ul>
      </section>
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
      <section className="card">
        <h2>Evidence</h2>
        <EvidenceList uris={briefing.evidence_references ?? []} />
      </section>
    </main>
  );
}
