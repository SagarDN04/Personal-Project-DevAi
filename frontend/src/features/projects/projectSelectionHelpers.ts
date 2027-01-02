import type { ProjectCardItem } from '@/features/projects/projectFixtures'
import type { BulkDeleteResponse, BulkDeleteResult } from '@/types/api'

export interface FailedProjectDeletion {
  repository_id: string
  name: string
  message: string
}

export interface ReconciledDeleteOutcome {
  nextSelectedIds: string[]
  failedItems: FailedProjectDeletion[]
  toastType: 'success' | 'warning' | 'error'
  toastTitle: string
  toastMessage: string
}

export function isProjectSelectable(project: ProjectCardItem): boolean {
  return !project.isDemo
}

export function getSelectableProjectIds(projects: ProjectCardItem[]): string[] {
  return projects.filter(isProjectSelectable).map((project) => project.id)
}

export function toggleProjectSelection(
  selectedIds: string[],
  projectId: string,
  projects: ProjectCardItem[]
): string[] {
  const target = projects.find((project) => project.id === projectId)
  if (!target || !isProjectSelectable(target)) {
    return selectedIds
  }
  if (selectedIds.includes(projectId)) {
    return selectedIds.filter((id) => id !== projectId)
  }
  return [...selectedIds, projectId]
}

export function selectAllProjects(projects: ProjectCardItem[]): string[] {
  return getSelectableProjectIds(projects)
}

export function clearProjectSelection(): string[] {
  return []
}

export function pruneStaleSelections(
  selectedIds: string[],
  eligibleProjects: ProjectCardItem[]
): string[] {
  const validIds = new Set(getSelectableProjectIds(eligibleProjects))
  return selectedIds.filter((id) => validIds.has(id))
}

function pluralizeProjects(count: number): string {
  return count === 1 ? 'project' : 'projects'
}

export function reconcileBulkDeleteResult(
  currentSelectedIds: string[],
  result: BulkDeleteResponse,
  projects: ProjectCardItem[]
): ReconciledDeleteOutcome {
  const projectMap = new Map(projects.map((p) => [p.id, p]))
  const deletedSet = new Set(result.deleted)
  const failedIds = result.failed.map((item) => item.repository_id)

  const remainingSelected = currentSelectedIds.filter((id) => !deletedSet.has(id))
  const nextSelectedIds = Array.from(new Set([...remainingSelected, ...failedIds])).filter(
    (id) => {
      const proj = projectMap.get(id)
      return !proj || isProjectSelectable(proj)
    }
  )

  const failedItems: FailedProjectDeletion[] = result.failed.map((item: BulkDeleteResult) => ({
    repository_id: item.repository_id,
    name: projectMap.get(item.repository_id)?.name || item.repository_id,
    message: item.message || 'Deletion failed.',
  }))

  const requestedCount = result.total_requested || result.total_deleted + result.total_failed
  const deletedCount = result.total_deleted
  const failedCount = result.total_failed

  if (failedCount === 0) {
    return {
      nextSelectedIds,
      failedItems: [],
      toastType: 'success',
      toastTitle: `${deletedCount} ${pluralizeProjects(deletedCount)} deleted`,
      toastMessage: `Successfully removed ${deletedCount} ${pluralizeProjects(deletedCount)} from the workspace.`,
    }
  }

  const toastType = deletedCount > 0 ? 'warning' : 'error'
  const toastTitle = deletedCount > 0 ? 'Partial Deletion Completed' : 'Deletion Failed'
  const toastMessage = `${requestedCount} ${pluralizeProjects(requestedCount)} selected. ${deletedCount} successfully deleted. ${failedCount} deletion${failedCount === 1 ? '' : 's'} failed.`

  return {
    nextSelectedIds,
    failedItems,
    toastType,
    toastTitle,
    toastMessage,
  }
}
