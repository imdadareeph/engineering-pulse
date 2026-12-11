import { Nav, loadAbout } from "../ui";

export default async function SettingsPage() {
  let about;
  try {
    about = await loadAbout();
  } catch {
    about = { detail: "The Engineering Pulse API is not reachable on port 8080." };
  }
  return (
    <main>
      <Nav current="settings" />
      <p className="muted">Engineering Pulse · local</p>
      <h1>Settings</h1>
      <p className="muted">Read only. API keys and the session token are not shown and cannot be entered here.</p>
      {about.detail ? <p>{about.detail}</p> : null}
      <section className="card">
        <h2>About</h2>
        <p>LLM provider: {about.llm_provider ?? "unknown"}</p>
        <p>LLM model: {about.llm_model ?? "unknown"}</p>
        <p>Embedding provider: {about.embed_provider ?? "unknown"}</p>
        <p>Embedding model: {about.embed_model ?? "unknown"}</p>
        <p>Remote LLM: {about.remote_llm_enabled ? "enabled" : "off"}</p>
      </section>
    </main>
  );
}
