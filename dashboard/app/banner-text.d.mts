export function remoteBannerText(
  about:
    | {
        remote_llm_enabled?: boolean;
        llm_provider?: string;
        remote_full_scopes?: string[];
        detail?: string;
      }
    | null
    | undefined,
): string | null;
