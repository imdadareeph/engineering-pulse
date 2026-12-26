import { AnswerLabel } from "../components/llm";
import { EvidenceList, Filters, FindingChip, PageHeader, StatusChip } from "../components/ui";
import { DRIFT_TYPES, firstParam, formatWindow, listOrNone, loadReport, type DriftReport } from "../lib/reports";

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
      <PageHeader
        eyebrow="Engineering Pulse · local"
        title="Drift"
        subtitle={`${report.window?.label ?? `last ${days} days`}${
          report.window?.start ? ` · ${formatWindow(report.window.start)} to ${formatWindow(report.window.end)}` : ""
        }`}
      />
      <Filters days={days} repository={repository} findingType={findingType} types={DRIFT_TYPES} />
      {report.detail ? (
        <div className="alert alert-error" role="status">
          <strong>Could not load the live drift report.</strong>
          <p>{report.detail}</p>
        </div>
      ) : null}
      {report.summary ? (
        <section className="card card-static" style={{ marginTop: 24 }}>
          <StatusChip kind="active">Window summary</StatusChip>
          <h2 className="text-h2" style={{ marginTop: 12 }}>
            Summary
          </h2>
          <AnswerLabel provider={report.model?.provider} model={report.model?.model} />
          <p>{report.summary}</p>
        </section>
      ) : null}
      {findings.length === 0 && !report.detail ? (
        <div className="empty-state" style={{ marginTop: 24 }}>
          No drift findings match these filters. Clear the repository or finding type and try again.
        </div>
      ) : null}
      {findings.map((finding) => {
        const correlation = finding.correlation ?? {};
        return (
          <section className="card card-static" key={finding.id} style={{ marginTop: 24 }}>
            <div className="chip-row">
              <FindingChip type={finding.finding_type} />
              {finding.severity ? <StatusChip kind="warning">{finding.severity}</StatusChip> : null}
            </div>
            <h2 className="text-h2" style={{ marginTop: 12 }}>
              {finding.repository ? `${finding.repository}: ` : ""}
              {finding.title}
            </h2>
            {finding.metadata?.key_path ? (
              <p className="muted">
                <code>{finding.metadata.key_path}</code>
                {finding.metadata.environment ? ` · ${finding.metadata.environment}` : ""}
                {finding.metadata.present_in?.length ? ` · present in ${finding.metadata.present_in.join(", ")}` : ""}
                {finding.metadata.reference_environments?.length
                  ? ` · compared with ${finding.metadata.reference_environments.join(", ")}`
                  : ""}
              </p>
            ) : null}
            {finding.metadata?.coordinate ? (
              <p className="muted">
                <code>{finding.metadata.coordinate}</code>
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
      <section className="card card-static" style={{ marginTop: 24 }}>
        <h2 className="text-h2">All evidence</h2>
        <div style={{ marginTop: 16 }}>
          <EvidenceList uris={report.evidence_references ?? []} />
        </div>
      </section>
    </main>
  );
}
