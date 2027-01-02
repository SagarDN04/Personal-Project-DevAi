import type { FolderImportFile } from '@/types/api'

export const IGNORED_FOLDER_SEGMENTS = new Set<string>([
  'node_modules',
  '.git',
  'venv',
  '.venv',
  'env',
  '__pycache__',
  '.idea',
  '.vscode',
  'dist',
  'build',
  '.next',
  '.nuxt',
  '.tox',
  '.pytest_cache',
  'coverage',
  '.turbo',
  '.cache',
])

export const DEFAULT_MAX_FOLDER_FILES = 5000
export const DEFAULT_MAX_FOLDER_BYTES = 50 * 1024 * 1024

export interface FolderSelectionSummary {
  folderName: string
  files: FolderImportFile[]
  totalSizeBytes: number
  skippedIgnoredCount: number
  source: 'fs-access' | 'webkitdirectory'
  directoryHandle?: DirectoryHandleLike
}

export type FolderPickerResult =
  | { status: 'selected'; selection: FolderSelectionSummary }
  | { status: 'cancelled' }

export class FolderImportError extends Error {
  readonly code: 'unsupported' | 'permission-denied' | 'empty' | 'limit-exceeded' | 'read-failed'

  constructor(
    code: 'unsupported' | 'permission-denied' | 'empty' | 'limit-exceeded' | 'read-failed',
    message: string
  ) {
    super(message)
    this.name = 'FolderImportError'
    this.code = code
  }
}

export interface DirectoryHandleLike {
  kind: 'directory'
  name: string
  values(): AsyncIterable<DirectoryHandleLike | FileHandleLike>
  getDirectoryHandle?(name: string, options?: { create?: boolean }): Promise<DirectoryHandleLike>
  getFileHandle?(name: string, options?: { create?: boolean }): Promise<FileHandleLike>
}

export interface FileHandleLike {
  kind: 'file'
  name: string
  getFile(): Promise<File>
  createWritable?(): Promise<{ write(data: string): Promise<void>; close(): Promise<void> }>
}

export function supportsDirectoryPicker(win: any = typeof window !== 'undefined' ? window : undefined): boolean {
  return Boolean(win && typeof win.showDirectoryPicker === 'function')
}

export function isIgnoredRelativePath(relativePath: string): boolean {
  const normalized = relativePath.replace(/\\/g, '/')
  const parts = normalized.split('/').filter(Boolean)
  // Check directory segments (exclude the leaf filename itself)
  return parts.slice(0, -1).some((part) => IGNORED_FOLDER_SEGMENTS.has(part))
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function yieldToBrowserLoop(): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, 0)
  })
}

export async function collectFilesFromDirectoryHandle(
  rootHandle: DirectoryHandleLike,
  options?: {
    maxFiles?: number
    maxBytes?: number
    onScanProgress?: (scannedFiles: number) => void
  }
): Promise<FolderSelectionSummary> {
  const maxFiles = options?.maxFiles ?? DEFAULT_MAX_FOLDER_FILES
  const maxBytes = options?.maxBytes ?? DEFAULT_MAX_FOLDER_BYTES
  const collected: FolderImportFile[] = []
  let totalSizeBytes = 0
  let skippedIgnoredCount = 0
  let processedEntries = 0

  async function walk(dirHandle: DirectoryHandleLike, prefix: string): Promise<void> {
    for await (const entry of dirHandle.values()) {
      processedEntries += 1
      if (processedEntries % 50 === 0) {
        await yieldToBrowserLoop()
      }

      if (entry.kind === 'directory') {
        if (IGNORED_FOLDER_SEGMENTS.has(entry.name)) {
          skippedIgnoredCount += 1
          continue
        }
        const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name
        await walk(entry, nextPrefix)
        continue
      }

      const relPath = prefix ? `${prefix}/${entry.name}` : entry.name
      if (isIgnoredRelativePath(relPath)) {
        skippedIgnoredCount += 1
        continue
      }

      if (collected.length + 1 > maxFiles) {
        throw new FolderImportError(
          'limit-exceeded',
          `Selected folder exceeds the maximum limit of ${maxFiles} files.`
        )
      }

      const file = await entry.getFile()
      totalSizeBytes += file.size
      if (totalSizeBytes > maxBytes) {
        throw new FolderImportError(
          'limit-exceeded',
          `Selected folder exceeds the maximum import size of ${formatBytes(maxBytes)}.`
        )
      }

      collected.push({ relativePath: relPath, file })
      options?.onScanProgress?.(collected.length)
    }
  }

  await walk(rootHandle, '')

  return {
    folderName: rootHandle.name || 'local-project',
    files: collected,
    totalSizeBytes,
    skippedIgnoredCount,
    source: 'fs-access',
    directoryHandle: rootHandle,
  }
}

export async function writeFilesToDirectoryHandle(
  rootHandle: DirectoryHandleLike,
  files: Array<{ relative_path: string; content: string }>,
  overwriteConflicts: boolean = false
): Promise<{ written: string[]; conflicts: string[] }> {
  const written: string[] = []
  const conflicts: string[] = []
  if (!rootHandle.getDirectoryHandle || !rootHandle.getFileHandle) {
    return { written, conflicts }
  }

  for (const entry of files) {
    const parts = entry.relative_path.replace(/\\/g, '/').split('/').filter(Boolean)
    if (parts.length === 0 || parts.some((p) => p === '..' || p === '.')) {
      continue
    }
    let dirCursor: DirectoryHandleLike = rootHandle
    for (const dirSeg of parts.slice(0, -1)) {
      if (!dirCursor.getDirectoryHandle) break
      dirCursor = await dirCursor.getDirectoryHandle(dirSeg, { create: true })
    }
    const leaf = parts[parts.length - 1]
    if (!dirCursor.getFileHandle) continue

    if (!overwriteConflicts) {
      try {
        const existingHandle = await dirCursor.getFileHandle(leaf, { create: false })
        const existingFile = await existingHandle.getFile()
        const existingText = await existingFile.text()
        if (existingText !== entry.content) {
          conflicts.push(entry.relative_path)
          continue
        }
      } catch {
        // Does not exist yet -> safe to create
      }
    }

    const targetHandle = await dirCursor.getFileHandle(leaf, { create: true })
    if (targetHandle.createWritable) {
      const writable = await targetHandle.createWritable()
      await writable.write(entry.content)
      await writable.close()
      written.push(entry.relative_path)
    }
  }
  return { written, conflicts }
}

export async function pickDirectoryWithFSAccess(options?: {
  win?: any
  maxFiles?: number
  maxBytes?: number
  onScanProgress?: (scannedFiles: number) => void
}): Promise<FolderPickerResult> {
  const win = options?.win ?? (typeof window !== 'undefined' ? window : undefined)
  if (!supportsDirectoryPicker(win)) {
    throw new FolderImportError(
      'unsupported',
      'Your browser does not support native directory picking.'
    )
  }

  let dirHandle: DirectoryHandleLike
  try {
    try {
      dirHandle = await win.showDirectoryPicker({ mode: 'readwrite' })
    } catch (rwErr: any) {
      if (rwErr?.name === 'AbortError' || rwErr?.name === 'NotAllowedError' || rwErr?.name === 'SecurityError') {
        throw rwErr
      }
      dirHandle = await win.showDirectoryPicker({ mode: 'read' })
    }
  } catch (err: any) {
    if (err?.name === 'AbortError') {
      return { status: 'cancelled' }
    }
    if (err?.name === 'NotAllowedError' || err?.name === 'SecurityError') {
      throw new FolderImportError(
        'permission-denied',
        'Folder access permission was denied. Please grant read access to import this folder.'
      )
    }
    throw new FolderImportError(
      'read-failed',
      err?.message || 'Could not open the selected folder.'
    )
  }

  try {
    const selection = await collectFilesFromDirectoryHandle(dirHandle, {
      maxFiles: options?.maxFiles,
      maxBytes: options?.maxBytes,
      onScanProgress: options?.onScanProgress,
    })
    return { status: 'selected', selection }
  } catch (err: any) {
    if (err instanceof FolderImportError) {
      throw err
    }
    if (err?.name === 'NotAllowedError' || err?.name === 'SecurityError') {
      throw new FolderImportError(
        'permission-denied',
        'Read permission was revoked while scanning the folder.'
      )
    }
    throw new FolderImportError(
      'read-failed',
      err?.message || 'Failed while reading files from the selected folder.'
    )
  }
}

export function extractFilesFromWebkitFileList(
  fileList: ArrayLike<File & { webkitRelativePath?: string }>,
  options?: {
    maxFiles?: number
    maxBytes?: number
  }
): FolderSelectionSummary {
  const maxFiles = options?.maxFiles ?? DEFAULT_MAX_FOLDER_FILES
  const maxBytes = options?.maxBytes ?? DEFAULT_MAX_FOLDER_BYTES
  const files: FolderImportFile[] = []
  let folderName = ''
  let totalSizeBytes = 0
  let skippedIgnoredCount = 0

  for (let i = 0; i < fileList.length; i += 1) {
    const file = fileList[i]
    const rawRel = (file.webkitRelativePath || file.name || '').replace(/\\/g, '/')
    const segments = rawRel.split('/').filter(Boolean)

    if (!folderName && segments.length > 1) {
      folderName = segments[0]
    }

    const relPath =
      segments.length > 1 && segments[0] === folderName
        ? segments.slice(1).join('/')
        : segments.join('/')

    if (!relPath) continue

    if (isIgnoredRelativePath(relPath)) {
      skippedIgnoredCount += 1
      continue
    }

    if (files.length + 1 > maxFiles) {
      throw new FolderImportError(
        'limit-exceeded',
        `Selected folder exceeds the maximum limit of ${maxFiles} files.`
      )
    }

    totalSizeBytes += file.size
    if (totalSizeBytes > maxBytes) {
      throw new FolderImportError(
        'limit-exceeded',
        `Selected folder exceeds the maximum import size of ${formatBytes(maxBytes)}.`
      )
    }

    files.push({ relativePath: relPath, file })
  }

  return {
    folderName: folderName || 'local-project',
    files,
    totalSizeBytes,
    skippedIgnoredCount,
    source: 'webkitdirectory',
  }
}

export function validateFolderImportSelection(
  selection: FolderSelectionSummary | null
): string | null {
  if (!selection) return 'Please select a local project folder.'
  if (!selection.folderName || !selection.folderName.trim()) {
    return 'Please provide a valid project folder name.'
  }
  if (selection.files.length === 0 && selection.skippedIgnoredCount > 0) {
    return `Selected folder '${selection.folderName}' contains ${selection.skippedIgnoredCount} skipped entries (node_modules, .git, dist, etc.), but 0 eligible source or configuration files to import.`
  }
  return null
}
