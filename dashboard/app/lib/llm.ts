export type LlmAbout = {
  llm_provider?: string;
  llm_model?: string;
  embed_provider?: string;
  embed_model?: string;
  remote_llm_enabled?: boolean;
  remote_full_scopes?: string[];
  detail?: string;
};

const api = process.env.NEXT_PUBLIC_PULSE_API ?? "http://127.0.0.1:8080";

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
