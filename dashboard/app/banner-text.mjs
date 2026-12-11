export function remoteBannerText(about) {
  if (!about || !about.remote_llm_enabled) {
    return null;
  }
  const scopes = (about.remote_full_scopes || []).filter((scope) => String(scope).trim());
  const base = `Redacted, access-filtered data leaves this Mac. Active cloud provider: ${about.llm_provider}.`;
  if (scopes.length === 0) {
    return base;
  }
  return `${base} Full detail is enabled for ${scopes.join(", ")}.`;
}
