import Link from "next/link";
import { IconChat, IconDrift, IconRadar, IconStar } from "./components/icons";
import { StatusChip } from "./components/ui";
import { loadDriftOrDemo, loadPulseStatus, loadRadarOrDemo } from "./lib/reports";

export default async function HomePage() {
  const [status, radar, drift] = await Promise.all([
    loadPulseStatus(),
    loadRadarOrDemo("30"),
    loadDriftOrDemo("30"),
  ]);
  const findings = radar.briefing.findings ?? [];
  const driftFindings = drift.report.findings ?? [];
  const sources = ["Git mirror", "Jira ENG", "Confluence", "Config hashes"];

  return (
    <main>
      <section className="hero">
        <span className="chip chip-new">Local-First Engineering Intelligence</span>
        <h1 className="text-hero" style={{ marginTop: 16 }}>
          See what changed, with evidence you can trust.
        </h1>
        <p className="text-body-lg" style={{ maxWidth: 720, marginTop: 16 }}>
          Engineering Pulse tracks Git, Jira, Confluence, and configuration changes on this machine. Change
          Radar, Drift, and Chat all read the same access-filtered evidence.
        </p>
        <div className="hero-actions" style={{ marginTop: 24 }}>
          <Link className="btn btn-primary btn-lg" href="/change-radar">
            <IconRadar width={22} height={22} />
            Open Change Radar
          </Link>
          <Link className="btn btn-secondary btn-lg" href="/chat">
            <IconChat width={22} height={22} />
            Launch AI Chat
          </Link>
          <Link className="btn btn-ghost btn-lg" href="/drift">
            <IconDrift width={22} height={22} />
            Inspect Drift
          </Link>
        </div>
        <div className="metric-row" style={{ marginTop: 24 }}>
          <span className="metric-pill">
            <IconStar width={18} height={18} />
            30-day window
          </span>
          <span className="metric-pill">{radar.briefing.change_count ?? 0} commits tracked</span>
          <span className="metric-pill">{findings.length} radar findings</span>
          <span className="metric-pill">{driftFindings.length} drift findings</span>
          <span className="metric-pill">{status.connected ? "Live API" : "Demo briefing"}</span>
        </div>
      </section>

      <section className="section">
        <div className="section-head">
          <div>
            <h2 className="text-h2">Modules</h2>
            <p className="muted">Jump into the views that already have live or demo data.</p>
          </div>
        </div>
        <div className="grid-3">
          <article className="card">
            <StatusChip kind={status.connected ? "complete" : "new"}>{status.connected ? "Live" : "Demo"}</StatusChip>
            <h3 className="text-h3" style={{ marginTop: 12 }}>
              Change Radar
            </h3>
            <p>Brief the last window of commits, Jira links, config edits, and secret-rotation findings.</p>
            <p className="muted">{findings.length} findings · {radar.briefing.change_count ?? 0} commits</p>
            <Link className="btn btn-primary" href="/change-radar">
              Open Radar
            </Link>
          </article>
          <article className="card">
            <StatusChip kind="active">Compare</StatusChip>
            <h3 className="text-h3" style={{ marginTop: 12 }}>
              Drift
            </h3>
            <p>Spot libraries and config keys that disagree across payments-service and ledger-service.</p>
            <p className="muted">{driftFindings.length} drift findings in the current window</p>
            <Link className="btn btn-secondary" href="/drift">
              Open Drift
            </Link>
          </article>
          <article className="card">
            <StatusChip kind="new">New</StatusChip>
            <h3 className="text-h3" style={{ marginTop: 12 }}>
              AI Chat
            </h3>
            <p>Ask research, repository, deployment, radar, or drift questions and keep named chat history.</p>
            <p className="muted">Grounded in Change Radar and Drift evidence</p>
            <Link className="btn btn-ghost" href="/chat">
              Launch Chat
            </Link>
          </article>
        </div>
      </section>

      <section className="section">
        <div className="grid-2">
          <article className="card card-static">
            <h2 className="text-h2">Recent highlights</h2>
            <ul className="list" style={{ marginTop: 16 }}>
              {findings.slice(0, 4).map((finding) => (
                <li key={`${finding.finding_type}-${finding.title}`}>
                  <span className="chip chip-active">{finding.finding_type}</span>
                  <span>
                    {finding.repository ? `${finding.repository}: ` : ""}
                    {finding.title}
                  </span>
                </li>
              ))}
            </ul>
          </article>
          <article className="card card-static">
            <h2 className="text-h2">Connected sources</h2>
            <p>The demo organization wires these sources into one local briefing.</p>
            <ul className="list" style={{ marginTop: 16 }}>
              {sources.map((source) => (
                <li key={source}>
                  <StatusChip kind="complete">Ready</StatusChip>
                  {source}
                </li>
              ))}
            </ul>
            <h3 className="text-h3" style={{ marginTop: 24 }}>
              Quick start
            </h3>
            <p>
              Open Change Radar for the 30-day briefing, check Drift for shared-library skew, then ask Chat to
              explain ENG-1024 with evidence.
            </p>
          </article>
        </div>
      </section>
    </main>
  );
}
