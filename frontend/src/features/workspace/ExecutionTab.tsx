import React, { useEffect, useState } from 'react'
import {
  Play,
  AlertTriangle,
  RotateCcw,
  ShieldCheck,
  FilePlus,
  FileMinus,
  FileEdit,
  Clock,
  Terminal,
  Activity,
  Layers,
  ArrowRight,
  Ban,
  CheckCircle2,
  XCircle,
  FolderCheck,
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { Card } from '@/components/ui/Card'
import { Modal } from '@/components/ui/Modal'
import { Input } from '@/components/ui/Input'
import { useToast } from '@/components/ui/Toast'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { getLocalDirectoryHandle } from '@/features/projects/localDirectoryStore'
import { writeFilesToDirectoryHandle } from '@/features/projects/folderImportHelpers'
import type {
  ExecutionPlanResponse,
  ExecutionResponse,
  FinalizeExecutionResponse,
  RollbackResponse,
  ValidationReportResponse,
  ValidationResponse,
} from '@/types/api'
import {
  canRollbackExecution,
  canTriggerValidation,
  formatFrameworkLabel,
  getParsedTestTotal,
  getValidationOutcomeAlert,
  hasPlannedTestingTaskResult,
  isDependencyBlockedTask,
} from './executionHelpers'

interface ExecutionTabProps {
  projectId: string
  activePlan: ExecutionPlanResponse | null
  onNavigateToPlanning: () => void
  currentExecution?: ExecutionResponse | null
  setCurrentExecution?: React.Dispatch<React.SetStateAction<ExecutionResponse | null>>
  currentValidation?: ValidationResponse | ValidationReportResponse | null
  setCurrentValidation?: React.Dispatch<
    React.SetStateAction<ValidationResponse | ValidationReportResponse | null>
  >
  rollbackInfo?: RollbackResponse | null
  setRollbackInfo?: React.Dispatch<React.SetStateAction<RollbackResponse | null>>
}

function getTaskBadgeProps(status: string, isBlocked: boolean): {
  variant: 'success' | 'error' | 'warning' | 'default'
  label: string
} {
  if (isBlocked) {
    return { variant: 'warning', label: 'BLOCKED' }
  }
  switch (status) {
    case 'COMPLETED':
      return { variant: 'success', label: 'COMPLETED' }
    case 'NO_CHANGES_REQUIRED':
      return { variant: 'success', label: 'NO CHANGES REQUIRED' }
    case 'FAILED':
      return { variant: 'error', label: 'FAILED' }
    case 'SKIPPED':
      return { variant: 'default', label: 'SKIPPED' }
    default:
      return { variant: 'default', label: status || 'UNKNOWN' }
  }
}

export const ExecutionTab: React.FC<ExecutionTabProps> = ({
  projectId,
  activePlan,
  onNavigateToPlanning,
  currentExecution: controlledExecution,
  setCurrentExecution: setControlledExecution,
  currentValidation: controlledValidation,
  setCurrentValidation: setControlledValidation,
  rollbackInfo: controlledRollbackInfo,
  setRollbackInfo: setControlledRollbackInfo,
}) => {
  const { addToast } = useToast()
  const queryClient = useQueryClient()

  // Modal & notes state
  const [isConfirmModalOpen, setIsConfirmModalOpen] = useState(false)
  const [isRollbackModalOpen, setIsRollbackModalOpen] = useState(false)
  const [isFinalizeConflictModalOpen, setIsFinalizeConflictModalOpen] = useState(false)
  const [finalizeConflicts, setFinalizeConflicts] = useState<string[]>([])
  const [finalizationResult, setFinalizationResult] = useState<FinalizeExecutionResponse | null>(null)
  const [executionNotes, setExecutionNotes] = useState('')
  const [fetchedReportForExecId, setFetchedReportForExecId] = useState<string | null>(null)

  // Local fallbacks when rendered standalone without lifted WorkspacePage props
  const [localExecution, setLocalExecution] = useState<ExecutionResponse | null>(null)
  const [localValidation, setLocalValidation] = useState<
    ValidationResponse | ValidationReportResponse | null
  >(null)
  const [localRollbackInfo, setLocalRollbackInfo] = useState<RollbackResponse | null>(null)

  const currentExecution =
    controlledExecution !== undefined ? controlledExecution : localExecution
  const setCurrentExecution = setControlledExecution || setLocalExecution

  const currentValidation =
    controlledValidation !== undefined ? controlledValidation : localValidation
  const setCurrentValidation = setControlledValidation || setLocalValidation

  const rollbackInfo =
    controlledRollbackInfo !== undefined ? controlledRollbackInfo : localRollbackInfo
  const setRollbackInfo = setControlledRollbackInfo || setLocalRollbackInfo

  // Reset report tracking when switching projects or starting a new execution
  useEffect(() => {
    setFetchedReportForExecId(null)
  }, [projectId, currentExecution?.execution_id])

  // Polling query when execution is actively running (PENDING, GENERATING, VALIDATING, APPLYING)
  const isRunning =
    currentExecution &&
    ['PENDING', 'GENERATING', 'VALIDATING', 'APPLYING'].includes(currentExecution.status)

  useQuery({
    queryKey: ['execution-status', projectId, currentExecution?.execution_id],
    queryFn: async () => {
      if (!currentExecution?.execution_id) return null
      const statusRes = await api.getExecution(projectId, currentExecution.execution_id)
      setCurrentExecution((prev) =>
        prev
          ? {
              ...prev,
              status: statusRes.status,
              total_tasks: statusRes.total_tasks,
              completed_tasks: statusRes.completed_tasks,
              failed_tasks: statusRes.failed_tasks,
              rollback_available: statusRes.can_rollback,
              started_at: statusRes.started_at ?? prev.started_at,
              completed_at: statusRes.completed_at ?? prev.completed_at,
            }
          : null
      )
      return statusRes
    },
    enabled: Boolean(isRunning && currentExecution?.execution_id),
    refetchInterval: 3000,
  })

  const isExecutionComplete =
    currentExecution &&
    ['COMPLETED', 'PARTIALLY_COMPLETED', 'FAILED', 'ROLLED_BACK'].includes(currentExecution.status)

  const isRolledBack = Boolean(rollbackInfo || currentExecution?.status === 'ROLLED_BACK')

  // Automatically load persisted Testing Agent validation report once if execution ran one
  useEffect(() => {
    if (
      !currentExecution?.execution_id ||
      !isExecutionComplete ||
      isRolledBack ||
      currentValidation !== null ||
      fetchedReportForExecId === currentExecution.execution_id
    ) {
      return
    }
    if (!hasPlannedTestingTaskResult(currentExecution, activePlan?.tasks)) {
      return
    }

    let cancelled = false
    setFetchedReportForExecId(currentExecution.execution_id)
    api
      .getValidationReport(projectId, currentExecution.execution_id)
      .then((report) => {
        if (!cancelled) {
          setCurrentValidation(report)
        }
      })
      .catch(() => {
        // No persisted validation report found; user may still trigger manual validation
      })

    return () => {
      cancelled = true
    }
  }, [
    projectId,
    activePlan?.tasks,
    currentExecution,
    currentValidation,
    fetchedReportForExecId,
    isExecutionComplete,
    isRolledBack,
    setCurrentValidation,
  ])

  // 1. Execute Plan Mutation: POST /api/execution/{projectId}/plan/{planId}/execute
  const executePlanMutation = useMutation({
    mutationFn: async () => {
      if (!activePlan) throw new Error('No active plan selected.')
      return api.executePlan(projectId, activePlan.plan_id, true, executionNotes)
    },
    onSuccess: (data) => {
      setCurrentValidation(null)
      setRollbackInfo(null)
      setFinalizationResult(null)
      setFinalizeConflicts([])
      setFetchedReportForExecId(null)
      setCurrentExecution(data)
      setIsConfirmModalOpen(false)
      addToast({
        title: 'Execution Triggered',
        message: `Execution ID: ${data.execution_id.slice(0, 8)} (${data.status}). Workspace safely isolated.`,
        type: data.status === 'FAILED' ? 'warning' : 'success',
      })
    },
    onError: (err: any) => {
      addToast({
        title: 'Execution Failed to Start',
        message: err.response?.data?.detail || 'Could not trigger code generation.',
        type: 'error',
      })
    },
  })

  // 2. Rollback Mutation: POST /api/execution/{projectId}/{executionId}/rollback
  const rollbackMutation = useMutation({
    mutationFn: async () => {
      if (!currentExecution) throw new Error('No execution to roll back.')
      return api.rollbackExecution(projectId, currentExecution.execution_id)
    },
    onSuccess: (rbData) => {
      const nextStatus =
        rbData.rollback_status === 'ROLLED_BACK' || rbData.rollback_status === 'PARTIAL_ROLLBACK'
          ? 'ROLLED_BACK'
          : currentExecution?.status || 'ROLLED_BACK'

      if (currentExecution) {
        setCurrentExecution({
          ...currentExecution,
          status: nextStatus,
          rollback_available: false,
        })
      }
      setRollbackInfo(rbData)
      // Invalidate any prior PASSED/FAILED validation since execution workspace was reverted
      setCurrentValidation(null)
      setIsRollbackModalOpen(false)

      const hasErrors = Boolean(rbData.errors?.length) || rbData.rollback_status !== 'ROLLED_BACK'
      addToast({
        title: hasErrors ? 'Rollback Completed with Warnings' : 'Changes Rolled Back',
        message:
          rbData.message ||
          `Restored ${rbData.files_restored?.length || 0} files and removed ${rbData.files_removed?.length || 0} created files.`,
        type: hasErrors ? 'error' : 'warning',
      })
    },
    onError: (err: any) => {
      setIsRollbackModalOpen(false)
      addToast({
        title: 'Rollback Failed',
        message: err.response?.data?.detail || 'Could not revert changes.',
        type: 'error',
      })
    },
  })

  // 3. Validation Mutation: POST /api/validation/{projectId}/{executionId}/run
  const validateMutation = useMutation({
    mutationFn: async () => {
      if (!currentExecution) throw new Error('No execution run available for validation.')
      return api.runValidation(
        projectId,
        currentExecution.execution_id,
        'Automated workspace gate run'
      )
    },
    onSuccess: async (valRes) => {
      setCurrentValidation(valRes)
      try {
        const fullReport = await api.getValidationReport(projectId, valRes.execution_id)
        setCurrentValidation(fullReport)
      } catch {
        // Fallback to direct ValidationResponse when report fetch is unavailable
      }
      addToast({
        title: `Quality Gate: ${valRes.quality_gate_decision}`,
        message: valRes.message || 'Validation suite complete inside Docker sandbox.',
        type: valRes.quality_gate_decision === 'PASSED' ? 'success' : 'warning',
      })
    },
    onError: (err: any) => {
      addToast({
        title: 'Validation Trigger Failed',
        message: err.response?.data?.detail || 'Could not execute tests inside Docker sandbox.',
        type: 'error',
      })
    },
  })

  // Manual full log loader if user sees ValidationResponse without stdout/stderr
  const fetchReportMutation = useMutation({
    mutationFn: async () => {
      if (!currentExecution) throw new Error('No execution run available.')
      return api.getValidationReport(projectId, currentExecution.execution_id)
    },
    onSuccess: (report) => {
      setCurrentValidation(report)
    },
  })

  // 4. Finalize Execution Mutation: POST /api/execution/{projectId}/{executionId}/finalize
  const finalizeMutation = useMutation({
    mutationFn: async (overwriteConflicts: boolean = false) => {
      if (!currentExecution) throw new Error('No execution run available to finalize.')
      return api.finalizeExecution(
        projectId,
        currentExecution.execution_id,
        true,
        overwriteConflicts
      )
    },
    onSuccess: async (res, overwriteConflicts) => {
      if (res.status === 'CONFLICT_DETECTED') {
        setFinalizeConflicts(res.conflicts || [])
        setIsFinalizeConflictModalOpen(true)
        return
      }

      const localHandle = getLocalDirectoryHandle(projectId)
      if (localHandle && res.generated_files && res.generated_files.length > 0) {
        try {
          const handleRes = await writeFilesToDirectoryHandle(
            localHandle,
            res.generated_files,
            Boolean(overwriteConflicts)
          )
          if (handleRes.conflicts.length > 0 && !overwriteConflicts) {
            setFinalizeConflicts(handleRes.conflicts)
            setIsFinalizeConflictModalOpen(true)
            return
          }
        } catch {
          // Non-fatal: server workspace already synced
        }
      }

      setFinalizationResult(res)
      setIsFinalizeConflictModalOpen(false)
      setFinalizeConflicts([])
      if (currentExecution) {
        setCurrentExecution({
          ...currentExecution,
          lifecycle_state: res.lifecycle_state,
          finalization_required: false,
        })
      }
      queryClient.invalidateQueries({ queryKey: ['repositories'] })
      queryClient.invalidateQueries({ queryKey: ['repository', projectId] })
      queryClient.invalidateQueries({ queryKey: ['code-index', projectId] })
      addToast({
        title: 'Project Finalized',
        message:
          res.message ||
          `Synchronized ${res.files_written.length} files (${res.indexed_file_count} indexed).`,
        type: 'success',
      })
    },
    onError: (err: any) => {
      addToast({
        title: 'Finalization Failed',
        message: err.response?.data?.detail || 'Could not synchronize generated project files.',
        type: 'error',
      })
    },
  })

  // Case 1: No Plan or Plan Not Approved
  if (!activePlan || activePlan.approval_status !== 'APPROVED') {
    return (
      <div className="max-w-2xl mx-auto py-12 text-center space-y-4">
        <div className="w-12 h-12 rounded-full bg-accent-subtle mx-auto flex items-center justify-center">
          <Layers className="w-6 h-6 text-accent" />
        </div>
        <div className="space-y-1.5">
          <h3 className="text-base font-bold text-text-primary">No Approved Execution Plan</h3>
          <p className="text-xs text-text-secondary leading-relaxed max-w-md mx-auto">
            DevPilot AI enforces strict safety constraints. An implementation plan must be
            generated and authorized before code execution can begin.
          </p>
        </div>
        <Button
          variant="primary"
          size="md"
          onClick={onNavigateToPlanning}
          rightIcon={<ArrowRight className="w-4 h-4" />}
        >
          Go to Planning Council
        </Button>
      </div>
    )
  }

  const showRollbackButton = canRollbackExecution(currentExecution)
  const allowValidationButton = canTriggerValidation(
    currentExecution,
    currentValidation,
    isRolledBack
  )
  const validationReport = currentValidation as ValidationReportResponse | null
  const hasLogsLoaded =
    validationReport !== null &&
    (typeof validationReport.stdout === 'string' || typeof validationReport.stderr === 'string')
  const validationAlert = currentValidation ? getValidationOutcomeAlert(currentValidation) : null

  return (
    <div className="max-w-4xl mx-auto space-y-6 pb-12 animate-in fade-in duration-150">
      {/* Header Banner */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-border/80 pb-4">
        <div>
          <div className="flex items-center space-x-2">
            <Activity className="w-5 h-5 text-accent" />
            <h2 className="text-lg font-bold font-heading text-text-primary">
              Code Generation & Sandbox Execution
            </h2>
          </div>
          <p className="text-xs text-text-secondary mt-1">
            Applies verified AST patches into an isolated workspace copy. Original repository files
            are never modified directly.
          </p>
        </div>

        {currentExecution && (
          <Badge
            variant={
              currentExecution.status === 'COMPLETED'
                ? 'success'
                : currentExecution.status === 'PARTIALLY_COMPLETED'
                  ? 'warning'
                  : currentExecution.status === 'FAILED'
                    ? 'error'
                    : 'default'
            }
            size="md"
          >
            STATUS: {currentExecution.status}
          </Badge>
        )}
      </div>

      {/* Execution Initiation Section */}
      {!currentExecution && (
        <Card className="p-6 bg-surface border border-border space-y-4 text-center">
          <div className="max-w-md mx-auto space-y-2">
            <div className="font-mono text-xs text-text-muted">
              APPROVED PLAN: {activePlan.plan_id.slice(0, 8)} ({activePlan.tasks?.length || 0} Tasks)
            </div>
            <h3 className="text-base font-bold text-text-primary">
              Ready to Execute Implementation Plan
            </h3>
            <p className="text-xs text-text-secondary leading-relaxed">
              Multi-agent code generation will synthesize diffs, validate path boundaries, and apply
              changes into an isolated execution workspace.
            </p>
          </div>

          <Button
            variant="primary"
            size="lg"
            onClick={() => setIsConfirmModalOpen(true)}
            leftIcon={<Play className="w-4 h-4" />}
            className="mx-auto"
          >
            Execute Plan
          </Button>

          {executePlanMutation.isError && (
            <div
              role="alert"
              className="text-left p-3.5 rounded bg-status-error/10 border border-status-error/30 text-xs space-y-2"
            >
              <div className="flex items-start space-x-2">
                <XCircle className="w-4 h-4 text-status-error shrink-0 mt-0.5" />
                <div>
                  <span className="font-semibold text-status-error block">
                    Pre-Execution Validation Blocked
                  </span>
                  <p className="text-text-secondary mt-0.5">
                    {(executePlanMutation.error as any)?.response?.data?.detail ||
                      'Execution could not start.'}
                  </p>
                </div>
              </div>
              {(executePlanMutation.error as any)?.response?.data?.diagnostic && (
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 pt-1 font-mono text-[11px] text-text-muted border-t border-border/40">
                  <div>
                    Repo:{' '}
                    <span className="text-text-primary">
                      {(executePlanMutation.error as any).response.data.diagnostic.repository_id}
                    </span>
                  </div>
                  <div>
                    Status:{' '}
                    <span className="text-text-primary">
                      {
                        (executePlanMutation.error as any).response.data.diagnostic
                          .workspace_init_status
                      }
                    </span>
                  </div>
                  <div>
                    Source Exists:{' '}
                    <span className="text-text-primary">
                      {String(
                        (executePlanMutation.error as any).response.data.diagnostic
                          .source_directory_exists
                      )}
                    </span>
                  </div>
                  <div>
                    Discovered:{' '}
                    <span className="text-text-primary">
                      {
                        (executePlanMutation.error as any).response.data.diagnostic
                          .file_discovery_count
                      }
                    </span>
                  </div>
                  <div>
                    Excluded:{' '}
                    <span className="text-text-primary">
                      {
                        (executePlanMutation.error as any).response.data.diagnostic
                          .excluded_file_count
                      }
                    </span>
                  </div>
                  <div>
                    Path Check:{' '}
                    <span className="text-text-primary">
                      {(executePlanMutation.error as any).response.data.diagnostic.path_validation}
                    </span>
                  </div>
                </div>
              )}
            </div>
          )}
        </Card>
      )}

      {/* Plan Execution Confirmation Modal */}
      <Modal
        isOpen={isConfirmModalOpen}
        onClose={() => !executePlanMutation.isPending && setIsConfirmModalOpen(false)}
        title="Confirm Plan Execution"
      >
        <div className="space-y-4">
          <div className="p-3 bg-status-warning/10 border border-status-warning/30 rounded text-xs text-text-secondary space-y-1">
            <div className="flex items-center space-x-1.5 font-semibold text-text-primary">
              <AlertTriangle className="w-4 h-4 text-status-warning shrink-0" />
              <span>Safety Constraint Verification</span>
            </div>
            <p>
              Execution creates a dedicated isolated workspace copy. The original uploaded
              repository remains immutable.
            </p>
          </div>

          <Input
            label="Execution Notes (optional)"
            placeholder="e.g. Milestone 1 rollout"
            value={executionNotes}
            disabled={executePlanMutation.isPending}
            onChange={(e) => setExecutionNotes(e.target.value)}
          />

          <div className="flex justify-end space-x-2 pt-2">
            <Button
              variant="outline"
              size="sm"
              disabled={executePlanMutation.isPending}
              onClick={() => setIsConfirmModalOpen(false)}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              size="sm"
              isLoading={executePlanMutation.isPending}
              disabled={executePlanMutation.isPending}
              onClick={() => executePlanMutation.mutate()}
              leftIcon={<Play className="w-3.5 h-3.5" />}
            >
              Confirm & Execute
            </Button>
          </div>
        </div>
      </Modal>

      {/* Rollback Confirmation Modal */}
      <Modal
        isOpen={isRollbackModalOpen}
        onClose={() => !rollbackMutation.isPending && setIsRollbackModalOpen(false)}
        title="Confirm Execution Rollback"
      >
        <div className="space-y-4">
          <div className="p-3 bg-status-error/10 border border-status-error/30 rounded text-xs text-text-secondary space-y-1">
            <div className="flex items-center space-x-1.5 font-semibold text-status-error">
              <RotateCcw className="w-4 h-4 shrink-0" />
              <span>Revert Isolated Workspace Mutations</span>
            </div>
            <p>
              Rolling back restores modified files from snapshots, removes newly created files, and
              clears the prior validation status.
            </p>
          </div>

          <div className="flex justify-end space-x-2 pt-2">
            <Button
              variant="outline"
              size="sm"
              disabled={rollbackMutation.isPending}
              onClick={() => setIsRollbackModalOpen(false)}
            >
              Keep Changes
            </Button>
            <Button
              variant="danger"
              size="sm"
              isLoading={rollbackMutation.isPending}
              disabled={rollbackMutation.isPending}
              onClick={() => rollbackMutation.mutate()}
              leftIcon={<RotateCcw className="w-3.5 h-3.5" />}
            >
              Confirm Rollback
            </Button>
          </div>
        </div>
      </Modal>

      {/* Active Execution Presentation */}
      {currentExecution && (
        <div className="space-y-5">
          {/* Status & Metrics Card */}
          <Card className="p-5 bg-surface border border-border space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border/60 pb-3">
              <div>
                <span className="font-mono text-xs text-text-muted">
                  EXECUTION ID: {currentExecution.execution_id}
                </span>
                <h4 className="text-base font-bold text-text-primary mt-0.5">
                  Execution Run Summary
                </h4>
              </div>

              <div className="flex items-center space-x-2">
                {showRollbackButton && (
                  <Button
                    variant="danger"
                    size="sm"
                    isLoading={rollbackMutation.isPending}
                    disabled={rollbackMutation.isPending}
                    onClick={() => setIsRollbackModalOpen(true)}
                    leftIcon={<RotateCcw className="w-3.5 h-3.5" />}
                  >
                    Roll Back Changes
                  </Button>
                )}
              </div>
            </div>

            {/* Finalization Banner */}
            {finalizationResult && (
              <div className="p-3 rounded bg-status-success/10 border border-status-success/30 text-xs space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-status-success flex items-center space-x-1.5">
                    <FolderCheck className="w-3.5 h-3.5" />
                    <span>Project Synchronized & Finalized ({finalizationResult.files_written.length} files)</span>
                  </span>
                  <span className="font-mono text-[11px] text-text-muted">
                    Indexed {finalizationResult.indexed_file_count} files
                  </span>
                </div>
                <p className="text-text-secondary">{finalizationResult.message}</p>
              </div>
            )}

            {/* Execution-Level Failure / Warning Message */}
            {currentExecution.error_message && (
              <div
                role="alert"
                className="p-3 rounded bg-status-error/10 border border-status-error/30 text-xs text-text-primary flex items-start space-x-2"
              >
                <XCircle className="w-4 h-4 text-status-error shrink-0 mt-0.5" />
                <div>
                  <span className="font-semibold text-status-error block">Execution Issue</span>
                  <p className="text-text-secondary mt-0.5">{currentExecution.error_message}</p>
                </div>
              </div>
            )}

            {/* Rollback Result Banner */}
            {rollbackInfo && (
              <div className="p-3 rounded bg-status-warning/10 border border-status-warning/30 text-xs space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-text-primary flex items-center space-x-1.5">
                    <RotateCcw className="w-3.5 h-3.5 text-status-warning" />
                    <span>Rollback Result: {rollbackInfo.rollback_status}</span>
                  </span>
                  <span className="font-mono text-[11px] text-text-muted">
                    Restored {rollbackInfo.files_restored?.length || 0} • Removed{' '}
                    {rollbackInfo.files_removed?.length || 0}
                  </span>
                </div>
                <p className="text-text-secondary">{rollbackInfo.message}</p>
                {rollbackInfo.errors && rollbackInfo.errors.length > 0 && (
                  <ul className="list-disc pl-5 text-status-error text-[11px] space-y-0.5">
                    {rollbackInfo.errors.map((errMsg, idx) => (
                      <li key={idx}>{errMsg}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            {/* Metrics Grid */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-3 rounded-card bg-bg-secondary/40 border border-border/60">
                <span className="text-[10px] text-text-muted uppercase block font-medium">
                  Total Tasks
                </span>
                <span className="text-lg font-bold font-mono text-text-primary">
                  {currentExecution.total_tasks}
                </span>
              </div>

              <div className="p-3 rounded-card bg-bg-secondary/40 border border-border/60">
                <span className="text-[10px] text-text-muted uppercase block font-medium">
                  Completed
                </span>
                <span className="text-lg font-bold font-mono text-status-success">
                  {currentExecution.completed_tasks}
                </span>
              </div>

              <div className="p-3 rounded-card bg-bg-secondary/40 border border-border/60">
                <span className="text-[10px] text-text-muted uppercase block font-medium">
                  Failed / Skipped
                </span>
                <span className="text-lg font-bold font-mono text-status-error">
                  {currentExecution.failed_tasks}
                  {typeof (currentExecution.tasks_skipped ?? currentExecution.skipped_tasks) === 'number' &&
                  (currentExecution.tasks_skipped ?? currentExecution.skipped_tasks ?? 0) > 0
                    ? ` / ${currentExecution.tasks_skipped ?? currentExecution.skipped_tasks}`
                    : ''}
                </span>
              </div>

              <div className="p-3 rounded-card bg-bg-secondary/40 border border-border/60">
                <span className="text-[10px] text-text-muted uppercase block font-medium">
                  Files Touched
                </span>
                <span className="text-lg font-bold font-mono text-accent">
                  {(currentExecution.files_created?.length || 0) +
                    (currentExecution.files_modified?.length || 0) +
                    (currentExecution.files_deleted?.length || 0)}
                </span>
              </div>
            </div>

            {/* Workspace Provenance & Inspection Evidence Strip */}
            {(typeof currentExecution.files_discovered === 'number' ||
              typeof currentExecution.files_inspected === 'number' ||
              currentExecution.workspace_init_status ||
              currentExecution.execution_workspace_ref ||
              currentExecution.quality_gate_verdict) && (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-1">
                <div className="p-2.5 rounded-card bg-bg-secondary/30 border border-border/50">
                  <span className="text-[10px] text-text-muted uppercase block font-medium">
                    Files Discovered
                  </span>
                  <span className="text-sm font-bold font-mono text-text-primary">
                    {currentExecution.files_discovered ?? 0}
                  </span>
                </div>

                <div className="p-2.5 rounded-card bg-bg-secondary/30 border border-border/50">
                  <span className="text-[10px] text-text-muted uppercase block font-medium">
                    Files Inspected
                  </span>
                  <span className="text-sm font-bold font-mono text-accent">
                    {currentExecution.files_inspected ?? 0}
                  </span>
                </div>

                <div className="p-2.5 rounded-card bg-bg-secondary/30 border border-border/50">
                  <span className="text-[10px] text-text-muted uppercase block font-medium">
                    Tasks Blocked
                  </span>
                  <span className="text-sm font-bold font-mono text-status-warning">
                    {currentExecution.tasks_blocked ?? 0}
                  </span>
                </div>

                <div className="p-2.5 rounded-card bg-bg-secondary/30 border border-border/50">
                  <span className="text-[10px] text-text-muted uppercase block font-medium">
                    Workspace / Gate
                  </span>
                  <span className="text-xs font-semibold font-mono text-text-primary block truncate">
                    {currentExecution.workspace_init_status || 'INITIALIZED'}
                    {currentExecution.quality_gate_verdict
                      ? ` • ${currentExecution.quality_gate_verdict}`
                      : ''}
                  </span>
                </div>

                {(currentExecution.source_repository_ref || currentExecution.execution_workspace_ref) && (
                  <div className="col-span-2 sm:col-span-4 px-2.5 py-2 rounded bg-bg-secondary/20 border border-border/40 text-[11px] font-mono text-text-muted flex flex-wrap gap-x-4 gap-y-1">
                    {currentExecution.source_repository_ref && (
                      <span>Source: {currentExecution.source_repository_ref}</span>
                    )}
                    {currentExecution.execution_workspace_ref && (
                      <span>Isolated Workspace: {currentExecution.execution_workspace_ref}</span>
                    )}
                    {currentExecution.test_framework_detected && (
                      <span>
                        Framework: {formatFrameworkLabel(currentExecution.test_framework_detected)} (
                        {currentExecution.tests_passed ?? 0}/{currentExecution.tests_executed ?? 0} passed)
                      </span>
                    )}
                  </div>
                )}
              </div>
            )}

            {/* Polling Notice if Running */}
            {isRunning && (
              <div className="p-3 bg-accent-subtle/50 rounded border border-accent/20 flex items-center space-x-2 text-xs text-accent">
                <Clock className="w-3.5 h-3.5 animate-spin" />
                <span>
                  Execution in progress. Polling status from FastAPI backend every 3 seconds...
                </span>
              </div>
            )}

            {/* Task Execution Breakdown */}
            {currentExecution.task_results && currentExecution.task_results.length > 0 && (
              <div className="space-y-2 pt-2">
                <h5 className="text-xs font-bold text-text-primary">Task Execution Breakdown</h5>
                <div className="space-y-2">
                  {currentExecution.task_results.map((task) => {
                    const isBlocked = isDependencyBlockedTask(task)
                    const badge = getTaskBadgeProps(task.status, isBlocked)
                    return (
                      <div
                        key={task.task_id}
                        className="p-3 rounded bg-bg-secondary/40 border border-border/60 text-xs space-y-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center space-x-2 min-w-0">
                            <span className="font-mono text-[11px] text-text-muted shrink-0">
                              {task.task_id}
                            </span>
                            {task.task_type && (
                              <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-surface border border-border text-text-secondary shrink-0">
                                {task.task_type}
                              </span>
                            )}
                            <span className="font-semibold text-text-primary truncate">
                              {task.task_title || task.task_id}
                            </span>
                          </div>
                          <Badge variant={badge.variant} size="sm">
                            {badge.label}
                          </Badge>
                        </div>

                        {task.output_summary && (
                          <div className="p-2 rounded bg-surface border border-border/60 text-[11px] text-text-secondary whitespace-pre-wrap leading-relaxed">
                            {task.output_summary}
                          </div>
                        )}

                        {task.accessed_files && task.accessed_files.length > 0 && (
                          <div className="font-mono text-[10px] text-text-muted truncate">
                            Inspected ({task.accessed_files.length}): {task.accessed_files.slice(0, 6).join(', ')}
                          </div>
                        )}

                        {task.changes_applied && task.changes_applied.length > 0 && (
                          <div className="font-mono text-[11px] text-text-secondary">
                            Applied: {task.changes_applied.join(', ')}
                          </div>
                        )}

                        {task.error_message && (
                          <div
                            className={`text-[11px] flex items-start space-x-1.5 ${
                              isBlocked ? 'text-status-warning' : 'text-status-error'
                            }`}
                          >
                            <Ban className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                            <span>{task.error_message}</span>
                          </div>
                        )}

                        {task.validation_results &&
                          task.validation_results.some(
                            (v) => v.status !== 'VALID' || (v.warnings && v.warnings.length > 0)
                          ) && (
                            <div className="text-[11px] text-text-muted space-y-0.5 pt-0.5">
                              {task.validation_results.map((v, vIdx) => (
                                <div key={vIdx}>
                                  <span className="font-mono">
                                    {v.change_type} {v.target_file}: {v.status}
                                  </span>
                                  {v.rejection_reason && (
                                    <span className="text-status-error ml-1.5">
                                      ({v.rejection_reason})
                                    </span>
                                  )}
                                  {v.warnings && v.warnings.length > 0 && (
                                    <span className="text-status-warning ml-1.5">
                                      [{v.warnings.join('; ')}]
                                    </span>
                                  )}
                                </div>
                              ))}
                            </div>
                          )}
                      </div>
                    )
                  })}
                </div>
              </div>
            )}

            {/* Modified Files Breakdown */}
            <div className="space-y-2 pt-2">
              <h5 className="text-xs font-bold text-text-primary">Affected Files</h5>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60 space-y-1">
                  <div className="flex items-center space-x-1.5 text-xs font-medium text-status-success">
                    <FilePlus className="w-3.5 h-3.5" />
                    <span>Created ({currentExecution.files_created?.length || 0})</span>
                  </div>
                  <div className="text-[11px] font-mono text-text-secondary break-all">
                    {currentExecution.files_created?.join(', ') || 'None'}
                  </div>
                </div>

                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60 space-y-1">
                  <div className="flex items-center space-x-1.5 text-xs font-medium text-accent">
                    <FileEdit className="w-3.5 h-3.5" />
                    <span>Modified ({currentExecution.files_modified?.length || 0})</span>
                  </div>
                  <div className="text-[11px] font-mono text-text-secondary break-all">
                    {currentExecution.files_modified?.join(', ') || 'None'}
                  </div>
                </div>

                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60 space-y-1">
                  <div className="flex items-center space-x-1.5 text-xs font-medium text-status-error">
                    <FileMinus className="w-3.5 h-3.5" />
                    <span>Deleted ({currentExecution.files_deleted?.length || 0})</span>
                  </div>
                  <div className="text-[11px] font-mono text-text-secondary break-all">
                    {currentExecution.files_deleted?.join(', ') || 'None'}
                  </div>
                </div>
              </div>
            </div>
          </Card>

          {/* Finalize Conflict Resolution Modal */}
          <Modal
            isOpen={isFinalizeConflictModalOpen}
            onClose={() => !finalizeMutation.isPending && setIsFinalizeConflictModalOpen(false)}
            title="Destination File Conflicts Detected"
          >
            <div className="space-y-4">
              <div className="p-3 bg-status-warning/10 border border-status-warning/30 rounded text-xs text-text-secondary space-y-1.5">
                <p className="font-semibold text-status-warning">
                  The following destination files already exist with different contents:
                </p>
                <ul className="list-disc pl-5 font-mono text-[11px] max-h-36 overflow-y-auto space-y-0.5">
                  {finalizeConflicts.map((c) => (
                    <li key={c}>{c}</li>
                  ))}
                </ul>
              </div>
              <div className="flex justify-end gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={finalizeMutation.isPending}
                  onClick={() => setIsFinalizeConflictModalOpen(false)}
                >
                  Keep Existing Files
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  isLoading={finalizeMutation.isPending}
                  onClick={() => finalizeMutation.mutate(true)}
                >
                  Approve Overwrite & Finalize
                </Button>
              </div>
            </div>
          </Modal>

          {/* Automated Testing & Quality Gate Section */}
          <Card className="p-5 bg-surface border border-border space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border/60 pb-3">
              <div>
                <div className="flex items-center space-x-2">
                  <ShieldCheck className="w-4 h-4 text-status-success" />
                  <h4 className="text-sm font-bold text-text-primary">
                    Docker Sandbox Automated Testing & Quality Gate
                  </h4>
                </div>
                <p className="text-xs text-text-secondary mt-0.5">
                  Executes tests inside non-root Docker container with network disabled and dropped
                  capabilities.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {currentValidation && !hasLogsLoaded && !isRolledBack && (
                  <Button
                    variant="outline"
                    size="sm"
                    isLoading={fetchReportMutation.isPending}
                    disabled={fetchReportMutation.isPending}
                    onClick={() => fetchReportMutation.mutate()}
                  >
                    Load Console Output
                  </Button>
                )}

                <Button
                  variant="primary"
                  size="sm"
                  isLoading={validateMutation.isPending}
                  disabled={!allowValidationButton || validateMutation.isPending}
                  onClick={() => validateMutation.mutate()}
                  leftIcon={<Terminal className="w-3.5 h-3.5" />}
                >
                  {currentValidation ? 'Validated' : 'Run Sandbox Tests'}
                </Button>

                {isExecutionComplete &&
                  !isRolledBack &&
                  (currentExecution.finalization_required ||
                    currentExecution.lifecycle_state === 'READY_FOR_FINALIZATION') &&
                  currentExecution.lifecycle_state !== 'FINALIZED' && (
                    <Button
                      variant="primary"
                      size="sm"
                      isLoading={finalizeMutation.isPending}
                      disabled={finalizeMutation.isPending}
                      onClick={() => finalizeMutation.mutate(false)}
                      leftIcon={<FolderCheck className="w-3.5 h-3.5" />}
                    >
                      Finalize Project
                    </Button>
                  )}

                {currentExecution.lifecycle_state === 'FINALIZED' && (
                  <Badge variant="success" size="sm">
                    Finalized
                  </Badge>
                )}
              </div>
            </div>

            {isRolledBack && (
              <div className="p-3 rounded bg-bg-secondary/50 border border-border text-xs text-text-secondary">
                Changes have been rolled back. Validation results were invalidated and sandbox tests
                are disabled for the reverted execution.
              </div>
            )}

            {/* Validation Results if Run */}
            {currentValidation && validationAlert && (
              <div className="space-y-4 pt-1">
                {/* Authoritative Outcome Alert (OOM / Timeout / Blocked / Failed / Incomplete / Passed) */}
                <div
                  role="status"
                  className={`p-3 rounded-card border text-xs flex items-start space-x-2.5 ${
                    validationAlert.kind === 'passed'
                      ? 'bg-status-success/10 border-status-success/30 text-text-primary'
                      : validationAlert.kind === 'oom' ||
                          validationAlert.kind === 'timeout' ||
                          validationAlert.kind === 'failed'
                        ? 'bg-status-error/10 border-status-error/30 text-text-primary'
                        : 'bg-status-warning/10 border-status-warning/30 text-text-primary'
                  }`}
                >
                  {validationAlert.kind === 'passed' ? (
                    <CheckCircle2 className="w-4 h-4 text-status-success shrink-0 mt-0.5" />
                  ) : validationAlert.kind === 'oom' ||
                    validationAlert.kind === 'timeout' ||
                    validationAlert.kind === 'failed' ? (
                    <XCircle className="w-4 h-4 text-status-error shrink-0 mt-0.5" />
                  ) : (
                    <AlertTriangle className="w-4 h-4 text-status-warning shrink-0 mt-0.5" />
                  )}
                  <div className="space-y-0.5">
                    <span className="font-bold block">{validationAlert.title}</span>
                    <p className="text-text-secondary">{validationAlert.detail}</p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-card bg-bg-secondary/60 border border-border">
                  <div className="space-y-1">
                    <span className="text-[10px] text-text-muted uppercase font-mono block">
                      DECISION
                    </span>
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant={
                          currentValidation.quality_gate_decision === 'PASSED'
                            ? 'success'
                            : currentValidation.quality_gate_decision === 'FAILED'
                              ? 'error'
                              : currentValidation.quality_gate_decision === 'BLOCKED'
                                ? 'warning'
                                : 'default'
                        }
                        size="md"
                      >
                        GATE: {currentValidation.quality_gate_decision}
                      </Badge>
                      <Badge variant="default" size="sm">
                        Framework: {formatFrameworkLabel(currentValidation.framework)}
                      </Badge>
                      {currentValidation.oom_killed && (
                        <Badge variant="error" size="sm">
                          OOM KILLED (512 MiB)
                        </Badge>
                      )}
                      {currentValidation.timed_out && (
                        <Badge variant="error" size="sm">
                          TIMED OUT
                        </Badge>
                      )}
                      <span className="text-xs text-text-secondary font-mono">
                        Scope: {currentValidation.execution_scope || 'FULL'}
                      </span>
                    </div>
                  </div>

                  {typeof currentValidation.duration_seconds === 'number' && (
                    <span className="text-xs text-text-muted font-mono">
                      {currentValidation.duration_seconds.toFixed(2)}s
                    </span>
                  )}
                </div>

                {/* Test Metrics Breakdown */}
                <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
                  <div className="p-3 rounded bg-surface border border-border">
                    <span className="text-[10px] text-text-muted uppercase block">Tests Passed</span>
                    <span className="text-xl font-bold font-mono text-status-success">
                      {currentValidation.parsed_result?.passed ?? 0}
                    </span>
                  </div>

                  <div className="p-3 rounded bg-surface border border-border">
                    <span className="text-[10px] text-text-muted uppercase block">Failures</span>
                    <span className="text-xl font-bold font-mono text-status-error">
                      {currentValidation.parsed_result?.failed ?? 0}
                    </span>
                  </div>

                  <div className="p-3 rounded bg-surface border border-border">
                    <span className="text-[10px] text-text-muted uppercase block">Errors</span>
                    <span className="text-xl font-bold font-mono text-status-warning">
                      {currentValidation.parsed_result?.errors ?? 0}
                    </span>
                  </div>

                  <div className="p-3 rounded bg-surface border border-border">
                    <span className="text-[10px] text-text-muted uppercase block">Skipped</span>
                    <span className="text-xl font-bold font-mono text-text-secondary">
                      {currentValidation.parsed_result?.skipped ?? 0}
                    </span>
                  </div>

                  <div className="p-3 rounded bg-surface border border-border">
                    <span className="text-[10px] text-text-muted uppercase block">Total Run</span>
                    <span className="text-xl font-bold font-mono text-text-primary">
                      {getParsedTestTotal(currentValidation.parsed_result)}
                    </span>
                  </div>
                </div>

                {/* Sandbox Execution Metadata & Console Output */}
                {validationReport &&
                  (validationReport.command?.length ||
                    validationReport.docker_image ||
                    validationReport.stdout ||
                    validationReport.stderr) && (
                    <div className="space-y-2.5">
                      {(validationReport.docker_image || validationReport.command?.length) && (
                        <div className="text-[11px] font-mono text-text-secondary bg-bg-secondary/50 px-3 py-2 rounded border border-border/60 flex flex-wrap items-center justify-between gap-2">
                          {validationReport.command && validationReport.command.length > 0 && (
                            <span>Command: {validationReport.command.join(' ')}</span>
                          )}
                          {validationReport.docker_image && (
                            <span className="text-text-muted">
                              Image: {validationReport.docker_image}
                              {typeof validationReport.exit_code === 'number'
                                ? ` • Exit ${validationReport.exit_code}`
                                : ''}
                            </span>
                          )}
                        </div>
                      )}

                      {validationReport.stdout && (
                        <div className="space-y-1">
                          <span className="text-[10px] uppercase font-mono text-text-muted block">
                            Sandbox Stdout
                          </span>
                          <pre className="p-3 rounded bg-bg-secondary border border-border text-[11px] font-mono text-text-primary overflow-auto max-h-56 whitespace-pre-wrap">
                            {validationReport.stdout}
                          </pre>
                        </div>
                      )}

                      {validationReport.stderr && (
                        <div className="space-y-1">
                          <span className="text-[10px] uppercase font-mono text-status-warning block">
                            Sandbox Stderr
                          </span>
                          <pre className="p-3 rounded bg-bg-secondary border border-status-warning/30 text-[11px] font-mono text-text-secondary overflow-auto max-h-44 whitespace-pre-wrap">
                            {validationReport.stderr}
                          </pre>
                        </div>
                      )}
                    </div>
                  )}

                {/* Evidence / Reason Message */}
                <div className="p-3 rounded bg-bg-secondary/40 border border-border/50 text-xs text-text-secondary space-y-1">
                  <span className="font-semibold text-text-primary block">
                    Quality Gate Verdict:
                  </span>
                  <p>{currentValidation.message}</p>
                  {currentValidation.blocked_reason && (
                    <p className="text-status-warning text-[11px]">
                      Blocked Reason: {currentValidation.blocked_reason}
                    </p>
                  )}
                </div>
              </div>
            )}
          </Card>
        </div>
      )}
    </div>
  )
}
