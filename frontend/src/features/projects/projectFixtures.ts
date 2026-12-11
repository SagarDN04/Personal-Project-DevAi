import { api } from '@/services/apiClient'
import type { RepositoryAnalysisResponse } from '@/types/api'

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

export const DEMO_PROJECTS: ProjectCardItem[] = [
  {
    id: 'demo-auth-service',
    name: 'micro-auth-service',
    description: 'FastAPI authentication & token lifecycle service with JWT and Redis blacklist.',
    languages: ['Python'],
    frameworks: ['FastAPI', 'Pytest'],
    updatedAt: '12 mins ago',
    status: 'active',
    isDemo: true,
  },
  {
    id: 'demo-ecommerce-api',
    name: 'ecommerce-cart-engine',
    description: 'High-throughput inventory and shopping cart state machine with AST indexing.',
    languages: ['TypeScript', 'Python'],
    frameworks: ['Node.js', 'Express', 'Jest'],
    updatedAt: '2 hours ago',
    status: 'indexed',
    isDemo: true,
  },
  {
    id: 'demo-analytics-worker',
    name: 'event-stream-analyzer',
    description: 'Batch event processor with circular dependency analysis & quality gate checks.',
    languages: ['Python'],
    frameworks: ['FastAPI', 'Pytest'],
    updatedAt: 'Yesterday',
    status: 'completed',
    isDemo: true,
  },
]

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

export function mergeUploadedAndDemoProjects(
  uploadedRepos: RepositoryAnalysisResponse[] | undefined,
): ProjectCardItem[] {
  const realCards = (uploadedRepos || []).map(mapRepositoryToProjectCard)
  return [...realCards, ...DEMO_PROJECTS]
}

export interface IngestResult {
  repository: RepositoryAnalysisResponse
  indexedOk: boolean
  indexError?: string
}

export async function ingestAndIndexRepository(file: File): Promise<IngestResult> {
  const repository = await api.uploadRepository(file)
  try {
    await api.generateCodeIndex(repository.repository_id)
    return { repository, indexedOk: true }
  } catch (err: any) {
    const indexError =
      err?.response?.data?.detail || err?.message || 'AST index generation deferred.'
    return { repository, indexedOk: false, indexError }
  }
}
