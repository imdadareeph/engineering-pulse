import { AnswerLabel, EvidenceList, Filters, Nav, firstParam, loadReport } from "../ui";

const DRIFT_TYPES = [
  "DEPENDENCY_VERSION_INCONSISTENT",
  "DEPENDENCY_UPGRADE_MISSED",
  "CONFIG_KEY_MISSING_IN_ENV",
  "CONFIG_DRIFT_UNTICKETED",
] as const;

type Evidence = { uri: string; source_type: string; resource_id: string };
type DriftFinding = {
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
  evidence?: Evidence[];
  correlation?: {
    jira_keys?: string[];
    confluence_pages?: string[];
    commits?: string[];
    pull_requests?: string[];
  };
};

type DriftReport = {
  summary?: string;
  detail?: string;
  window?: { label?: string; start?: string; end?: string };
  findings?: DriftFinding[];
  evidence_references?: string[];
  model?: { provider?: string; model?: string };
};

export default async function DriftPage({
  searchParams,
}: {
  searchParams: Record<string, string | string[] | undefined>;
}) {
  const days = firstParam(searchParams, "days", "30");
  const repository = firstParam(searchParams, "repository");
  const findingType = firstParam(searchParams, "finding_type");
  let report: DriftReport;
  try {
    report = (await loadReport("drift", days, repository, findingType)) as DriftReport;
  } catch {
    report = { detail: "The Engineering Pulse API is not reachable on port 8080." };
  }
  const findings = report.findings ?? [];

  return (
    <main>
      <Nav current="drift" />
      <p className="muted">Engineering Pulse · local</p>
      <h1>Drift</h1>
      <p className="muted">
        {report.window?.label ?? `last ${days} days`}
        {report.window?.start ? ` · ${report.window.start} to ${report.window.end}` : ""}
      </p>
      <Filters days={days} repository={repository} findingType={findingType} types={DRIFT_TYPES} />
      {report.detail ? <p>{report.detail}</p> : null}
      {report.summary ? (
        <section className="card">
          <h2>Summary</h2>
          <AnswerLabel provider={report.model?.provider} model={report.model?.model} />
          <p>{report.summary}</p>
        </section>
      ) : null}
      {findings.map((finding) => {
        const correlation = finding.correlation ?? {};
        return (
          <section className="card" key={finding.id}>
            <h2>
              <code>{finding.finding_type}</code>
            </h2>
            <p>
              {finding.repository ? `${finding.repository}: ` : ""}
              {finding.title}
            </p>
            {finding.metadata?.key_path ? (
              <p className="muted">
                {finding.metadata.key_path}
                {finding.metadata.environment ? ` · ${finding.metadata.environment}` : ""}
                {finding.metadata.present_in?.length
                  ? ` · present in ${finding.metadata.present_in.join(", ")}`
                  : ""}
                {finding.metadata.reference_environments?.length
                  ? ` · compared with ${finding.metadata.reference_environments.join(", ")}`
                  : ""}
              </p>
            ) : null}
            {finding.metadata?.coordinate ? (
              <p className="muted">
                {finding.metadata.coordinate}
                {finding.metadata.current_version ? ` is ${finding.metadata.current_version}` : ""}
                {finding.metadata.upgraded_version ? `, others are on ${finding.metadata.upgraded_version}` : ""}
              </p>
            ) : null}
            <p>{finding.description}</p>
            <p className="muted">
              Jira {listOrNone(correlation.jira_keys)} · Confluence {listOrNone(correlation.confluence_pages)} ·
              commits {listOrNone(correlation.commits)} · pull requests {listOrNone(correlation.pull_requests)}
            </p>
            <EvidenceList uris={(finding.evidence ?? []).map((item) => item.uri)} />
          </section>
        );
      })}
      <section className="card">
        <h2>All evidence</h2>
        <EvidenceList uris={report.evidence_references ?? []} />
      </section>
    </main>
  );
}

function listOrNone(values: string[] | undefined): string {
  if (!values || values.length === 0) {
    return "none";
  }
  return values.join(", ");
}
