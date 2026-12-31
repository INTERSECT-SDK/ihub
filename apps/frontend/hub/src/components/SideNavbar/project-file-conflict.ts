/**
 * Whether a project file is a copy the notebook sync kept when the same file
 * changed in two places (`<name>.conflict-<user>[-n].<ext>`, see the
 * notebook image's `ihub_sync.conflict_name`).
 */
export function isSyncConflictCopy(name: string): boolean {
  return /.\.conflict-[^/]+$/.test(name)
}
