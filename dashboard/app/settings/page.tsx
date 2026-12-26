import { PageHeader, StatusChip } from "../components/ui";
import { loadAbout, type LlmAbout } from "../lib/llm";

export default async function SettingsPage() {
  let about: LlmAbout;
  try {
    about = await loadAbout();
  } catch {
    about = { detail: "The Engineering Pulse API is not reachable on port 8080." };
  }
  const scopes = (about.remote_full_scopes ?? []).filter((scope) => scope.trim());
  return (
    <main>
      <PageHeader
        eyebrow="Engineering Pulse · local"
        title="Settings"
        subtitle="Read only. API keys and the session token are not shown and cannot be entered here."
      />
      {about.detail ? (
        <div className="alert alert-error" role="status">
          <strong>Could not load model settings.</strong>
          <p>{about.detail}</p>
        </div>
      ) : null}
      <section className="card card-static" style={{ marginTop: 24 }}>
        <div className="chip-row">
          <StatusChip kind={about.remote_llm_enabled ? "warning" : "complete"}>
            {about.remote_llm_enabled ? "Remote LLM enabled" : "Local model"}
          </StatusChip>
        </div>
        <h2 className="text-h2" style={{ marginTop: 12 }}>
          About
        </h2>
        <ul className="list" style={{ marginTop: 16 }}>
          <li>
            <span className="muted">LLM provider</span>
            <strong>{about.llm_provider ?? "unknown"}</strong>
          </li>
          <li>
            <span className="muted">LLM model</span>
            <strong>{about.llm_model ?? "unknown"}</strong>
          </li>
          <li>
            <span className="muted">Embedding provider</span>
            <strong>{about.embed_provider ?? "unknown"}</strong>
          </li>
          <li>
            <span className="muted">Embedding model</span>
            <strong>{about.embed_model ?? "unknown"}</strong>
          </li>
          <li>
            <span className="muted">Remote LLM</span>
            <strong>{about.remote_llm_enabled ? "enabled" : "off"}</strong>
          </li>
          {scopes.length > 0 ? (
            <li>
              <span className="muted">Full-detail scopes</span>
              <strong>{scopes.join(", ")}</strong>
            </li>
          ) : null}
        </ul>
      </section>
    </main>
  );
}
