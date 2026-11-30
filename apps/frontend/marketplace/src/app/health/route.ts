/**
 * Liveness and readiness probe for the Marketplace UI (served at `/health`).
 * It needs no session or backend, so a probe reflects only this process.
 */
export function GET(): Response {
  return Response.json({ status: 'ok' })
}
