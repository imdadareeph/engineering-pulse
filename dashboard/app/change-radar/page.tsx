import { AnswerLabel } from "../components/llm";
import { EvidenceList, Filters, FindingChip, PageHeader, StatusChip } from "../components/ui";
import { FINDING_TYPES, firstParam, formatWindow, loadReport, type RadarBriefing } from "../lib/reports";

export default async function ChangeRadarPage({
  searchParams,
}: {
  searchParams: Record<string, string | string[] | undefined>;
}) {
  const days = firstParam(searchParams, "days", "30");
  const repository = firstParam(searchParams, "repository");
  const findingType = firstParam(searchParams, "finding_type");
  let briefing: RadarBriefing;
  try {
    briefing = (await loadReport("change_radar", days, repository, findingType)) as RadarBriefing;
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
      <PageHeader
        eyebrow="Engineering Pulse · local"
        title="Change Radar"
        subtitle={`${briefing.window?.label ?? `last ${days} days`}${
          briefing.window?.start ? ` · ${formatWindow(briefing.window.start)} to ${formatWindow(briefing.window.end)}` : ""
        }`}
      />
      <Filters days={days} repository={repository} findingType={findingType} types={FINDING_TYPES} />
      {briefing.detail ? (
        <div className="alert alert-error" role="status">
          <strong>Could not load the live briefing.</strong>
          <p>{briefing.detail}</p>
        </div>
      ) : null}
      {briefing.summary ? (
        <section className="card card-static" style={{ marginTop: 24 }}>
          <div className="chip-row">
            <StatusChip kind="active">Briefing</StatusChip>
            <span className="chip">{briefing.change_count ?? 0} commits</span>
          </div>
          <h2 className="text-h2" style={{ marginTop: 12 }}>
            Summary
          </h2>
          <AnswerLabel provider={briefing.model?.provider} model={briefing.model?.model} />
          <p>{briefing.summary}</p>
        </section>
      ) : null}
      <section className="card card-static" style={{ marginTop: 24 }}>
        <h2 className="text-h2">Findings</h2>
        {findings.length === 0 ? (
          <div className="empty-state" style={{ marginTop: 16 }}>
            No findings match these filters. Try a wider window or clear the repository field.
          </div>
        ) : (
          <ul className="list" style={{ marginTop: 16 }}>
            {findings.map((finding) => (
              <li key={`${finding.finding_type}-${finding.title}`}>
                <FindingChip type={finding.finding_type} />
                <span>
                  {finding.repository ? `${finding.repository}: ` : ""}
                  {finding.title}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="card card-static" style={{ marginTop: 24 }}>
        <h2 className="text-h2">Jira correlation</h2>
        <ul className="list" style={{ marginTop: 16 }}>
          {(briefing.jira_correlation ?? []).map((link) => (
            <li key={`${link.jira_key}-${link.revision}`}>
              <span className="chip chip-active">{link.jira_key}</span>
              <code>{link.revision.slice(0, 12)}</code>
              {link.pull_request ? <span className="chip">{link.pull_request}</span> : null}
            </li>
          ))}
        </ul>
      </section>
      <section className="card card-static" style={{ marginTop: 24 }}>
        <h2 className="text-h2">Configuration</h2>
        <ul className="list" style={{ marginTop: 16 }}>
          {(briefing.configuration_changes ?? []).map((change) => (
            <li key={`${change.path}-${change.key_path}-${change.change_type}`}>
              <code>{change.key_path}</code>
              <span>{change.path}</span>
              <span className="chip">{change.change_type}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className="card card-static" style={{ marginTop: 24 }}>
        <h2 className="text-h2">Secret exposure</h2>
        {(briefing.secret_exposure ?? []).length === 0 ? (
          <p className="muted">No secret-exposure findings in this view.</p>
        ) : (
          <ul className="list" style={{ marginTop: 16 }}>
            {(briefing.secret_exposure ?? []).map((finding, index) => (
              <li key={`${finding.severity}-${finding.title}-${index}`}>
                <StatusChip kind="warning">{finding.severity}</StatusChip>
                {finding.title}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="card card-static" style={{ marginTop: 24 }}>
        <h2 className="text-h2">Evidence</h2>
        <div style={{ marginTop: 16 }}>
          <EvidenceList uris={briefing.evidence_references ?? []} />
        </div>
      </section>
    </main>
  );
}
