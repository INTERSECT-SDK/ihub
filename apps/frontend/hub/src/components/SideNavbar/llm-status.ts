import type { LLMServerStatus } from '@ihub/utils/types/chat'

/** How often a visible LLM server is probed again. */
export const LLM_STATUS_REFRESH_INTERVAL = 60_000

/** Badge text and tooltip shown for an LLM server. */
export type LLMStatusDisplay = {
  status: string
  tooltip: string
}

/**
 * Maps a status-probe request state to the server badge.
 *
 * A failed request means iHub could not run the check, which says nothing
 * about the server itself, so it is shown as `unavailable` (neutral) rather
 * than `failed` (red).
 */
export function deriveLLMStatus(
  data: LLMServerStatus | undefined,
  error: unknown,
): LLMStatusDisplay {
  if (data) {
    return { status: data.status, tooltip: data.detail }
  }
  if (error) {
    return {
      status: 'unavailable',
      tooltip: 'iHub could not check this server. Try again later.',
    }
  }
  return { status: 'connecting', tooltip: 'Checking the server...' }
}
