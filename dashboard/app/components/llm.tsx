export function AnswerLabel({ provider, model }: { provider?: string; model?: string }) {
  if (!provider && !model) {
    return null;
  }
  return (
    <p className="muted">
      Answer from {provider || "unknown"} · {model || "unknown"}
    </p>
  );
}
