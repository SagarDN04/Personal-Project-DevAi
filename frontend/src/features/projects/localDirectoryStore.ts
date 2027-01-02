import type { DirectoryHandleLike } from './folderImportHelpers'

/**
 * In-memory registry mapping initialized empty repository IDs to the user's
 * browser File System Access directory handle (if granted in this session),
 * plus sessionStorage handoff of initial requirements / preferred stack from
 * the New Project modal into PlanningTab.
 */
const directoryHandles = new Map<string, DirectoryHandleLike>()

const INITIAL_SETUP_PREFIX = 'devpilot_initial_setup_'

export interface InitialProjectSetup {
  requirements: string
  selectedStack: string
  targetDirectory?: string
}

export function saveLocalDirectoryHandle(
  repositoryId: string,
  handle?: DirectoryHandleLike | null
): void {
  if (!repositoryId || !handle) return
  directoryHandles.set(repositoryId, handle)
}

export function getLocalDirectoryHandle(
  repositoryId?: string | null
): DirectoryHandleLike | undefined {
  if (!repositoryId) return undefined
  return directoryHandles.get(repositoryId)
}

export function clearLocalDirectoryHandle(repositoryId?: string | null): void {
  if (!repositoryId) return
  directoryHandles.delete(repositoryId)
}

export function saveInitialProjectSetup(
  repositoryId: string,
  setup: InitialProjectSetup
): void {
  if (!repositoryId) return
  try {
    if (typeof window !== 'undefined' && window.sessionStorage) {
      window.sessionStorage.setItem(
        `${INITIAL_SETUP_PREFIX}${repositoryId}`,
        JSON.stringify(setup)
      )
    }
  } catch {
    // Ignore storage access errors
  }
}

export function consumeInitialProjectSetup(
  repositoryId?: string | null
): InitialProjectSetup | null {
  if (!repositoryId) return null
  try {
    if (typeof window !== 'undefined' && window.sessionStorage) {
      const key = `${INITIAL_SETUP_PREFIX}${repositoryId}`
      const raw = window.sessionStorage.getItem(key)
      if (!raw) return null
      window.sessionStorage.removeItem(key)
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object') {
        return {
          requirements: typeof parsed.requirements === 'string' ? parsed.requirements : '',
          selectedStack: typeof parsed.selectedStack === 'string' ? parsed.selectedStack : 'auto',
          targetDirectory:
            typeof parsed.targetDirectory === 'string' ? parsed.targetDirectory : undefined,
        }
      }
    }
  } catch {
    // Ignore storage/parse errors
  }
  return null
}
