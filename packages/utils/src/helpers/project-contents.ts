/**
 * Build the iHub API URL that reads a project file or folder model.
 *
 * The server answers in the Jupyter contents format from whichever project
 * store it uses (`PROJECT_STORE`), so callers never talk to Jupyter directly.
 */
export function buildProjectContentsReadUrl(
  contentsPath: string,
  jupyterUser: string,
): string {
  const encodedPath = contentsPath.split('/').map(encodeURIComponent).join('/')
  const params = new URLSearchParams({ jupyter_user: jupyterUser })
  return `/api/v1/contents/read/${encodedPath}?${params.toString()}`
}

/** Parse the Jupyter user from a JupyterHub user-server URL (`.../user/<name>`). */
export function getJupyterUserFromServerUrl(serverUrl: string): string | null {
  const match = serverUrl.match(/\/user\/([^/]+)/)
  if (!match?.[1]) {
    return null
  }
  try {
    return decodeURIComponent(match[1])
  } catch {
    return match[1]
  }
}
