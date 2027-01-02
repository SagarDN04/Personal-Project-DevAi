import { api } from '@/services/apiClient'
import type { FolderImportFile, RepositoryAnalysisResponse } from '@/types/api'

export interface ProjectCardItem {
  id: string
  name: string
  description: string
  languages: string[]
  frameworks: string[]
  updatedAt: string
  status: 'active' | 'completed' | 'indexed'
  fileCount?: number
  isDemo?: boolean
}

function formatUploadedTime(timestamp?: string): string {
  if (!timestamp) return 'Just uploaded'
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return 'Uploaded'
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function mapRepositoryToProjectCard(repo: RepositoryAnalysisResponse): ProjectCardItem {
  const displayName = repo.repository_name || repo.name || repo.repository_id
  const languages = repo.languages?.length
    ? repo.languages
    : repo.detected_languages?.length
      ? repo.detected_languages
      : ['Unknown']
  const frameworks = repo.frameworks?.length ? repo.frameworks : ['Standard']
  const summary =
    repo.summary ||
    `Analyzed repository containing ${repo.file_count} files across ${languages.join(', ')}.`

  return {
    id: repo.repository_id,
    name: displayName,
    description: summary,
    languages,
    frameworks,
    updatedAt: formatUploadedTime(repo.uploaded_at),
    status: 'indexed',
    fileCount: repo.file_count,
    isDemo: false,
  }
}

export function mapRepositoriesToProjectCards(
  uploadedRepos: RepositoryAnalysisResponse[] | undefined,
): ProjectCardItem[] {
  return (uploadedRepos || []).map(mapRepositoryToProjectCard)
}

export interface IngestResult {
  repository: RepositoryAnalysisResponse
  indexedOk: boolean
  indexError?: string
}

async function indexAnalyzedRepository(
  repository: RepositoryAnalysisResponse
): Promise<IngestResult> {
  try {
    await api.generateCodeIndex(repository.repository_id)
    return { repository, indexedOk: true }
  } catch (err: any) {
    const indexError =
      err?.response?.data?.detail || err?.message || 'AST index generation deferred.'
    return { repository, indexedOk: false, indexError }
  }
}

export async function ingestAndIndexRepository(file: File): Promise<IngestResult> {
  const repository = await api.uploadRepository(file)
  return indexAnalyzedRepository(repository)
}

export async function ingestAndIndexFolder(
  folderName: string,
  files: FolderImportFile[],
  onProgress?: (percent: number) => void,
  skippedIgnoredCount = 0,
  options?: {
    targetDirectory?: string
    projectType?: string
    initialRequirements?: string
  }
): Promise<IngestResult> {
  const repository = await api.importFolder(
    folderName,
    files,
    onProgress,
    skippedIgnoredCount,
    options
  )
  return indexAnalyzedRepository(repository)
}
