import React, { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  FolderGit2,
  Search,
  Plus,
  ArrowRight,
  Trash2,
  AlertTriangle,
  CheckSquare,
  X,
  RotateCw,
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { Input } from '@/components/ui/Input'
import { Card } from '@/components/ui/Card'
import { Badge } from '@/components/ui/Badge'
import { EmptyState } from '@/components/ui/EmptyState'
import { Modal } from '@/components/ui/Modal'
import { Skeleton } from '@/components/ui/Skeleton'
import { useToast } from '@/components/ui/Toast'
import { api } from '@/services/apiClient'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { mapRepositoriesToProjectCards } from '@/features/projects/projectFixtures'
import { IngestRepositoryModal } from '@/features/projects/IngestRepositoryModal'
import {
  clearProjectSelection,
  getSelectableProjectIds,
  isProjectSelectable,
  pruneStaleSelections,
  reconcileBulkDeleteResult,
  selectAllProjects,
  toggleProjectSelection,
  type FailedProjectDeletion,
} from '@/features/projects/projectSelectionHelpers'
import type { BulkDeleteResponse } from '@/types/api'

export const ProjectsPage: React.FC = () => {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { addToast } = useToast()
  const [search, setSearch] = useState('')
  const [isUploadModalOpen, setIsUploadModalOpen] = useState(false)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [isDeleteModalOpen, setIsDeleteModalOpen] = useState(false)
  const [failedDeletions, setFailedDeletions] = useState<FailedProjectDeletion[]>([])

  const {
    data: uploadedRepos,
    isLoading,
    isError,
    refetch,
  } = useQuery({
    queryKey: ['repositories'],
    queryFn: api.listRepositories,
  })

  const allProjects = useMemo(
    () => mapRepositoriesToProjectCards(uploadedRepos),
    [uploadedRepos]
  )

  useEffect(() => {
    if (!uploadedRepos) return
    setSelectedIds((prev) => {
      const pruned = pruneStaleSelections(prev, allProjects)
      return pruned.length === prev.length ? prev : pruned
    })
  }, [uploadedRepos, allProjects])

  const deleteMutation = useMutation({
    mutationFn: (repositoryIds: string[]) => api.bulkDeleteRepositories(repositoryIds),
    onSuccess: (result: BulkDeleteResponse) => {
      for (const deletedId of result.deleted) {
        queryClient.removeQueries({ queryKey: ['repository', deletedId] })
        queryClient.removeQueries({ queryKey: ['code-index', deletedId] })
      }
      queryClient.invalidateQueries({ queryKey: ['repositories'] })
      const outcome = reconcileBulkDeleteResult(selectedIds, result, allProjects)
      setSelectedIds(outcome.nextSelectedIds)
      setFailedDeletions(outcome.failedItems)
      setIsDeleteModalOpen(false)
      addToast({
        title: outcome.toastTitle,
        message: outcome.toastMessage,
        type: outcome.toastType,
      })
    },
    onError: (err: any) => {
      addToast({
        title: 'Deletion Failed',
        message: err.response?.data?.detail || 'Could not delete the selected repositories.',
        type: 'error',
      })
    },
  })

  const filteredProjects = useMemo(
    () =>
      allProjects.filter(
        (p) =>
          p.name.toLowerCase().includes(search.toLowerCase()) ||
          p.description.toLowerCase().includes(search.toLowerCase()) ||
          p.languages.some((l) => l.toLowerCase().includes(search.toLowerCase())) ||
          p.frameworks.some((f) => f.toLowerCase().includes(search.toLowerCase()))
      ),
    [allProjects, search]
  )

  const eligibleFilteredIds = useMemo(
    () => getSelectableProjectIds(filteredProjects),
    [filteredProjects]
  )
  const eligibleAllIds = useMemo(() => getSelectableProjectIds(allProjects), [allProjects])

  const selectedProjects = useMemo(() => {
    const idSet = new Set(selectedIds)
    return allProjects.filter((p) => isProjectSelectable(p) && idSet.has(p.id))
  }, [allProjects, selectedIds])

  const allEligibleFilteredSelected =
    eligibleFilteredIds.length > 0 &&
    eligibleFilteredIds.every((id) => selectedIds.includes(id))

  const handleToggleSelect = (projectId: string) => {
    if (deleteMutation.isPending) return
    setSelectedIds((prev) => toggleProjectSelection(prev, projectId, allProjects))
  }

  const handleSelectAll = () => {
    if (deleteMutation.isPending) return
    const targetPool =
      eligibleFilteredIds.length > 0
        ? filteredProjects
        : allProjects
    setSelectedIds(selectAllProjects(targetPool))
  }

  const handleClearSelection = () => {
    if (deleteMutation.isPending) return
    setSelectedIds(clearProjectSelection())
  }

  const handleConfirmDelete = () => {
    if (deleteMutation.isPending || selectedIds.length === 0) return
    deleteMutation.mutate(selectedIds)
  }

  const handleRetryFailed = () => {
    if (deleteMutation.isPending || failedDeletions.length === 0) return
    const failedIds = failedDeletions.map((item) => item.repository_id)
    setSelectedIds(failedIds)
    setIsDeleteModalOpen(true)
  }

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 space-y-6 animate-in fade-in duration-150">
      {/* Page Heading */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-border/60 pb-6">
        <div>
          <h1 className="text-2xl font-bold font-heading text-text-primary tracking-tight">
            Repository Workspaces
          </h1>
          <p className="text-sm text-text-secondary mt-1">
            Manage and open isolated developer workspaces analyzed by DevPilot AI.
          </p>
        </div>

        <Button
          variant="primary"
          size="sm"
          onClick={() => setIsUploadModalOpen(true)}
          leftIcon={<Plus className="w-4 h-4" />}
        >
          Ingest Repository
        </Button>
      </div>

      {/* Filter / Search Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="max-w-md w-full">
          <Input
            placeholder="Search projects by name, language, or topic..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            leftIcon={<Search className="w-4 h-4" />}
          />
        </div>

        {eligibleAllIds.length > 0 && selectedIds.length === 0 && (
          <Button
            variant="outline"
            size="sm"
            onClick={handleSelectAll}
            disabled={eligibleFilteredIds.length === 0}
            leftIcon={<CheckSquare className="w-3.5 h-3.5" />}
          >
            Select All ({eligibleFilteredIds.length})
          </Button>
        )}
      </div>

      {/* Multi-Select Action Toolbar */}
      {selectedIds.length > 0 && (
        <div
          role="region"
          aria-label="Bulk selection toolbar"
          className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-card border border-accent/40 bg-surface-elevated px-4 py-3 shadow-subtle"
        >
          <div className="flex items-center gap-2.5">
            <Badge variant="accent" size="sm">
              {selectedIds.length}
            </Badge>
            <span className="text-sm font-semibold text-text-primary">
              {selectedIds.length} {selectedIds.length === 1 ? 'Project' : 'Projects'} Selected
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={handleSelectAll}
              disabled={allEligibleFilteredSelected || deleteMutation.isPending}
              leftIcon={<CheckSquare className="w-3.5 h-3.5" />}
            >
              Select All
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={handleClearSelection}
              disabled={deleteMutation.isPending}
              leftIcon={<X className="w-3.5 h-3.5" />}
            >
              Clear Selection
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={() => setIsDeleteModalOpen(true)}
              disabled={deleteMutation.isPending}
              isLoading={deleteMutation.isPending}
              leftIcon={<Trash2 className="w-3.5 h-3.5" />}
            >
              Delete Selected
            </Button>
          </div>
        </div>
      )}

      {/* Partial Failure Notice & Retry */}
      {failedDeletions.length > 0 && (
        <div
          role="alert"
          className="rounded-card border border-status-error/40 bg-status-error/10 px-4 py-3.5 space-y-2.5"
        >
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-status-error">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span className="text-xs font-semibold">
                {failedDeletions.length}{' '}
                {failedDeletions.length === 1 ? 'project' : 'projects'} failed to delete
              </span>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="danger"
                size="sm"
                onClick={handleRetryFailed}
                disabled={deleteMutation.isPending}
                leftIcon={<RotateCw className="w-3.5 h-3.5" />}
              >
                Retry Failed
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setFailedDeletions([])}
                disabled={deleteMutation.isPending}
              >
                Dismiss
              </Button>
            </div>
          </div>
          <ul className="space-y-1 text-xs text-text-secondary">
            {failedDeletions.map((item) => (
              <li key={item.repository_id} className="flex flex-wrap items-baseline gap-1.5">
                <span className="font-medium text-text-primary">{item.name}</span>
                <span className="font-mono text-[11px] text-text-muted">
                  ({item.repository_id.slice(0, 8)})
                </span>
                <span>— {item.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Projects List */}
      {isLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {[0, 1, 2].map((idx) => (
            <Card key={idx} className="space-y-3">
              <Skeleton className="h-5 w-1/3 rounded" />
              <Skeleton className="h-4 w-2/3 rounded" />
              <Skeleton className="h-3 w-full rounded" />
            </Card>
          ))}
        </div>
      ) : isError ? (
        <EmptyState
          icon={<FolderGit2 className="w-6 h-6" />}
          title="Could not load projects"
          description="Unable to fetch repository workspaces from the backend."
          action={
            <Button variant="secondary" size="sm" onClick={() => refetch()}>
              Retry
            </Button>
          }
        />
      ) : allProjects.length === 0 ? (
        <EmptyState
          icon={<FolderGit2 className="w-6 h-6" />}
          title="No projects yet"
          description="Ingest a repository ZIP archive or open a local project folder to get started."
          action={
            <Button
              variant="primary"
              size="sm"
              onClick={() => setIsUploadModalOpen(true)}
              leftIcon={<Plus className="w-4 h-4" />}
            >
              Ingest Repository
            </Button>
          }
        />
      ) : filteredProjects.length === 0 ? (
        <EmptyState
          icon={<FolderGit2 className="w-6 h-6" />}
          title="No projects match your filter"
          description="Try adjusting your search criteria or ingest a new repository archive."
          action={
            <Button variant="secondary" size="sm" onClick={() => setSearch('')}>
              Clear Filter
            </Button>
          }
        />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filteredProjects.map((proj) => {
            const selectable = isProjectSelectable(proj)
            const isSelected = selectable && selectedIds.includes(proj.id)

            return (
              <Card
                key={proj.id}
                interactive
                onClick={() => navigate(`/projects/${proj.id}/workspace`)}
                className={
                  isSelected
                    ? 'flex flex-col justify-between group h-full border-accent bg-accent-subtle/15'
                    : 'flex flex-col justify-between group h-full'
                }
              >
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2.5">
                      {selectable && (
                        <Checkbox
                          id={`select-project-${proj.id}`}
                          aria-label={`Select ${proj.name}`}
                          checked={isSelected}
                          disabled={deleteMutation.isPending}
                          onCheckedChange={() => handleToggleSelect(proj.id)}
                        />
                      )}
                      <div className="p-2 rounded-input bg-bg-secondary text-accent group-hover:bg-accent-subtle transition-colors">
                        <FolderGit2 className="w-4 h-4" />
                      </div>
                    </div>
                    <Badge
                      variant={
                        proj.status === 'active'
                          ? 'accent'
                          : proj.status === 'completed'
                          ? 'success'
                          : 'default'
                      }
                      size="sm"
                    >
                      {proj.isDemo ? `${proj.status} • Demo` : proj.status}
                    </Badge>
                  </div>

                  <h3 className="font-heading font-semibold text-sm text-text-primary group-hover:text-accent transition-colors pt-1">
                    {proj.name}
                  </h3>
                  <p className="text-xs text-text-secondary line-clamp-2 leading-relaxed">
                    {proj.description}
                  </p>
                </div>

                <div className="pt-4 border-t border-border/60 mt-4 flex items-center justify-between text-xs text-text-muted">
                  <div className="flex items-center gap-1.5 font-mono text-[11px]">
                    <span>{proj.languages.join('/')}</span>
                  </div>
                  <span className="flex items-center text-accent font-medium group-hover:translate-x-0.5 transition-transform">
                    Workspace <ArrowRight className="w-3.5 h-3.5 ml-1" />
                  </span>
                </div>
              </Card>
            )
          })}
        </div>
      )}

      {/* Permanent Deletion Confirmation Modal */}
      <Modal
        isOpen={isDeleteModalOpen}
        onClose={() => {
          if (!deleteMutation.isPending) setIsDeleteModalOpen(false)
        }}
        title="Confirm Permanent Deletion"
        description={`You are about to permanently delete ${selectedProjects.length} ${
          selectedProjects.length === 1 ? 'project' : 'projects'
        }.`}
      >
        <div className="space-y-4 py-1">
          <div className="rounded-input border border-status-error/30 bg-status-error/10 p-3 flex items-start gap-2.5">
            <AlertTriangle className="w-4 h-4 text-status-error shrink-0 mt-0.5" />
            <p className="text-xs text-text-primary leading-relaxed">
              This action is <strong>permanent and irreversible</strong>. All extracted repository
              files, AST indexes, plans, and validation records for the selected workspaces will be
              deleted from disk.
            </p>
          </div>

          <div className="space-y-1.5">
            <p className="text-xs font-medium text-text-secondary">
              Selected {selectedProjects.length === 1 ? 'project' : 'projects'} (
              {selectedProjects.length}):
            </p>
            <ul className="max-h-44 overflow-y-auto divide-y divide-border/60 rounded-input border border-border bg-bg-secondary/40">
              {selectedProjects.map((proj) => (
                <li
                  key={proj.id}
                  className="px-3 py-2 flex items-center justify-between gap-2 text-xs"
                >
                  <span className="font-medium text-text-primary truncate">{proj.name}</span>
                  <span className="font-mono text-[11px] text-text-muted shrink-0">
                    {proj.id.slice(0, 8)}
                  </span>
                </li>
              ))}
            </ul>
          </div>

          <div className="flex items-center justify-end gap-2.5 pt-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsDeleteModalOpen(false)}
              disabled={deleteMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={handleConfirmDelete}
              disabled={deleteMutation.isPending || selectedProjects.length === 0}
              isLoading={deleteMutation.isPending}
              leftIcon={<Trash2 className="w-3.5 h-3.5" />}
            >
              Permanently Delete
            </Button>
          </div>
        </div>
      </Modal>

      {/* Ingest Repository Modal (Upload ZIP or Open Local Folder) */}
      <IngestRepositoryModal
        isOpen={isUploadModalOpen}
        onClose={() => setIsUploadModalOpen(false)}
        title="Ingest New Repository"
        description="Upload a ZIP archive or open a local project folder to scan for AST symbols and initialize DevPilot AI."
      />
    </div>
  )
}
