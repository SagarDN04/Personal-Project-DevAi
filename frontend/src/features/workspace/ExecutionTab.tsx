import React, { useState } from 'react'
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
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { Card } from '@/components/ui/Card'
import { Modal } from '@/components/ui/Modal'
import { Input } from '@/components/ui/Input'
import { useToast } from '@/components/ui/Toast'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { ExecutionPlanResponse, ExecutionResponse, ValidationResponse } from '@/types/api'

interface ExecutionTabProps {
  projectId: string
  activePlan: ExecutionPlanResponse | null
  onNavigateToPlanning: () => void
}

export const ExecutionTab: React.FC<ExecutionTabProps> = ({
  projectId,
  activePlan,
  onNavigateToPlanning,
}) => {
  const { addToast } = useToast()

  // State
  const [isConfirmModalOpen, setIsConfirmModalOpen] = useState(false)
  const [executionNotes, setExecutionNotes] = useState('')
  const [currentExecution, setCurrentExecution] = useState<ExecutionResponse | null>(null)
  const [currentValidation, setCurrentValidation] = useState<ValidationResponse | null>(null)

  // Polling query when execution is actively running (GENERATING, VALIDATING, APPLYING)
  const isRunning =
    currentExecution &&
    ['PENDING', 'GENERATING', 'VALIDATING', 'APPLYING'].includes(currentExecution.status)

  useQuery({
    queryKey: ['execution-status', projectId, currentExecution?.execution_id],
    queryFn: async () => {
      if (!currentExecution?.execution_id) return null
      const res = await api.getExecution(projectId, currentExecution.execution_id)
      setCurrentExecution(res)
      return res
    },
    enabled: Boolean(isRunning && currentExecution?.execution_id),
    refetchInterval: 3000, // Explicit 3s interval polling
  })

  // 1. Execute Plan Mutation: POST /api/execution/{projectId}/plan/{planId}/execute
  const executePlanMutation = useMutation({
    mutationFn: async () => {
      if (!activePlan) throw new Error('No active plan selected.')
      return api.executePlan(projectId, activePlan.plan_id, true, executionNotes)
    },
    onSuccess: (data) => {
      setCurrentExecution(data)
      setIsConfirmModalOpen(false)
      addToast({
        title: 'Execution Triggered',
        message: `Execution ID: ${data.execution_id.slice(0, 8)} (${data.status}). Workspace safely isolated.`,
        type: 'success',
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
    onSuccess: () => {
      if (currentExecution) {
        setCurrentExecution({
          ...currentExecution,
          status: 'ROLLED_BACK',
          rollback_available: false,
        })
      }
      addToast({
        title: 'Changes Rolled Back',
        message: 'Pre-execution state restored safely from backup manifest.',
        type: 'warning',
      })
    },
    onError: (err: any) => {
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
      return api.runValidation(projectId, currentExecution.execution_id, 'Automated workspace gate run')
    },
    onSuccess: (valRes) => {
      setCurrentValidation(valRes)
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

  // Case 1: No Plan or Plan Not Approved
  if (!activePlan || activePlan.approval_status !== 'APPROVED') {
    return (
      <div className="max-w-2xl mx-auto py-12 text-center space-y-4">
        <div className="w-12 h-12 rounded-full bg-accent-subtle mx-auto flex items-center justify-center">
          <Layers className="w-6 h-6 text-accent" />
        </div>
        <div className="space-y-1.5">
          <h3 className="text-base font-bold text-text-primary">
            No Approved Execution Plan
          </h3>
          <p className="text-xs text-text-secondary leading-relaxed max-w-md mx-auto">
            DevPilot AI enforces strict safety constraints. An implementation plan must be generated and authorized before code execution can begin.
          </p>
        </div>
        <Button variant="primary" size="md" onClick={onNavigateToPlanning} rightIcon={<ArrowRight className="w-4 h-4" />}>
          Go to Planning Council
        </Button>
      </div>
    )
  }

  const isExecutionComplete =
    currentExecution &&
    ['COMPLETED', 'PARTIALLY_COMPLETED', 'FAILED', 'ROLLED_BACK'].includes(currentExecution.status)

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
            Applies verified AST patches into an isolated workspace copy. Original repository files are never modified directly.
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
              Multi-agent code generation will synthesize diffs, validate path boundaries, and apply changes into an isolated execution workspace.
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
        </Card>
      )}

      {/* Confirmation Modal */}
      <Modal
        isOpen={isConfirmModalOpen}
        onClose={() => setIsConfirmModalOpen(false)}
        title="Confirm Plan Execution"
      >
        <div className="space-y-4">
          <div className="p-3 bg-status-warning/10 border border-status-warning/30 rounded text-xs text-text-secondary space-y-1">
            <div className="flex items-center space-x-1.5 font-semibold text-text-primary">
              <AlertTriangle className="w-4 h-4 text-status-warning shrink-0" />
              <span>Safety Constraint Verification</span>
            </div>
            <p>
              Execution creates a dedicated isolated workspace copy. The original uploaded repository remains immutable.
            </p>
          </div>

          <Input
            label="Execution Notes (optional)"
            placeholder="e.g. Milestone 1 rollout"
            value={executionNotes}
            onChange={(e) => setExecutionNotes(e.target.value)}
          />

          <div className="flex justify-end space-x-2 pt-2">
            <Button variant="outline" size="sm" onClick={() => setIsConfirmModalOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              size="sm"
              isLoading={executePlanMutation.isPending}
              onClick={() => executePlanMutation.mutate()}
              leftIcon={<Play className="w-3.5 h-3.5" />}
            >
              Confirm & Execute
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
                {currentExecution.rollback_available && (
                  <Button
                    variant="danger"
                    size="sm"
                    isLoading={rollbackMutation.isPending}
                    onClick={() => rollbackMutation.mutate()}
                    leftIcon={<RotateCcw className="w-3.5 h-3.5" />}
                  >
                    Roll Back Changes
                  </Button>
                )}
              </div>
            </div>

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
                  Failed
                </span>
                <span className="text-lg font-bold font-mono text-status-error">
                  {currentExecution.failed_tasks}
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

            {/* Polling Notice if Running */}
            {isRunning && (
              <div className="p-3 bg-accent-subtle/50 rounded border border-accent/20 flex items-center space-x-2 text-xs text-accent">
                <Clock className="w-3.5 h-3.5 animate-spin" />
                <span>Execution in progress. Polling status from FastAPI backend every 3 seconds...</span>
              </div>
            )}

            {/* Modified Files Breakdown */}
            <div className="space-y-2 pt-2">
              <h5 className="text-xs font-bold text-text-primary">
                Affected Files
              </h5>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60 space-y-1">
                  <div className="flex items-center space-x-1.5 text-xs font-medium text-status-success">
                    <FilePlus className="w-3.5 h-3.5" />
                    <span>Created ({currentExecution.files_created?.length || 0})</span>
                  </div>
                  <div className="text-[11px] font-mono text-text-secondary truncate">
                    {currentExecution.files_created?.join(', ') || 'None'}
                  </div>
                </div>

                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60 space-y-1">
                  <div className="flex items-center space-x-1.5 text-xs font-medium text-accent">
                    <FileEdit className="w-3.5 h-3.5" />
                    <span>Modified ({currentExecution.files_modified?.length || 0})</span>
                  </div>
                  <div className="text-[11px] font-mono text-text-secondary truncate">
                    {currentExecution.files_modified?.join(', ') || 'None'}
                  </div>
                </div>

                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60 space-y-1">
                  <div className="flex items-center space-x-1.5 text-xs font-medium text-status-error">
                    <FileMinus className="w-3.5 h-3.5" />
                    <span>Deleted ({currentExecution.files_deleted?.length || 0})</span>
                  </div>
                  <div className="text-[11px] font-mono text-text-secondary truncate">
                    {currentExecution.files_deleted?.join(', ') || 'None'}
                  </div>
                </div>
              </div>
            </div>
          </Card>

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
                  Executes tests inside non-root Docker container with network disabled and dropped capabilities.
                </p>
              </div>

              <Button
                variant="primary"
                size="sm"
                isLoading={validateMutation.isPending}
                disabled={!isExecutionComplete}
                onClick={() => validateMutation.mutate()}
                leftIcon={<Terminal className="w-3.5 h-3.5" />}
              >
                Run Sandbox Tests
              </Button>
            </div>

            {/* Validation Results if Run */}
            {currentValidation && (
              <div className="space-y-4 pt-1">
                <div className="flex items-center justify-between p-3 rounded-card bg-bg-secondary/60 border border-border">
                  <div className="space-y-0.5">
                    <span className="text-[10px] text-text-muted uppercase font-mono">
                      DECISION
                    </span>
                    <div className="flex items-center space-x-2">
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
                        Framework: {currentValidation.framework}
                      </Badge>
                      <span className="text-xs text-text-secondary font-mono">
                        Scope: {currentValidation.execution_scope || 'FULL'}
                      </span>
                    </div>
                  </div>

                  {currentValidation.duration_seconds && (
                    <span className="text-xs text-text-muted font-mono">
                      {currentValidation.duration_seconds.toFixed(2)}s
                    </span>
                  )}
                </div>

                {/* Test Metrics Breakdown */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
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
                </div>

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
