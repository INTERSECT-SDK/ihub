/**
 * Liveness and readiness probe for the Hub UI (served at `/hub/health`).
 * It needs no session or backend, so a probe reflects only this process.
 */
export function GET(): Response {
  return Response.json({ status: 'ok' })
}
