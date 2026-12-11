import type {
  ExecutionResponse,
  ParsedTestResult,
  TaskExecutionResult,
  ValidationReportResponse,
  ValidationResponse,
} from '@/types/api'

/**
 * Determine whether rollback is actually available for an execution run.
 * ExecutionResponse omits `rollback_available`; we derive it from status and mutated files.
 */
export function canRollbackExecution(execution: ExecutionResponse | null): boolean {
  if (!execution) return false
  if (['ROLLED_BACK', 'ROLLING_BACK', 'PENDING', 'GENERATING'].includes(execution.status)) {
    return false
  }
  if (typeof execution.rollback_available === 'boolean') {
    return execution.rollback_available
  }
  const touchedCount =
    (execution.files_created?.length || 0) +
    (execution.files_modified?.length || 0) +
    (execution.files_deleted?.length || 0)
  return touchedCount > 0
}

/**
 * Determine whether an execution is eligible to trigger POST /api/validation/{repo}/{exec}/run.
 */
export function canTriggerValidation(
  execution: ExecutionResponse | null,
  validation: ValidationResponse | ValidationReportResponse | null,
  rollbackCompleted: boolean
): boolean {
  if (!execution || rollbackCompleted || validation !== null) return false
  return execution.status === 'COMPLETED' || execution.status === 'PARTIALLY_COMPLETED'
}

/**
 * Detect whether a SKIPPED task was blocked due to an upstream dependency failure/skip.
 */
export function isDependencyBlockedTask(task: TaskExecutionResult): boolean {
  if (task.status !== 'SKIPPED' || !task.error_message) return false
  return /blocked:|prerequisite dependency/i.test(task.error_message)
}

/**
 * Detect whether an execution already executed an in-plan Testing Agent validation task.
 */
export function hasPlannedTestingTaskResult(
  execution: ExecutionResponse | null,
  plannedTasks?: Array<{ task_id: string; assigned_agent?: string }>
): boolean {
  if (!execution?.task_results || !plannedTasks) return false
  const testingIds = new Set(
    plannedTasks
      .filter((t) => (t.assigned_agent || '').trim().toLowerCase() === 'testing agent')
      .map((t) => t.task_id)
  )
  return execution.task_results.some(
    (r) => testingIds.has(r.task_id) && (r.status === 'COMPLETED' || r.status === 'FAILED')
  )
}

/**
 * Compute total test count safely from backend ParsedTestResult (passed + failed + errors + skipped).
 */
export function getParsedTestTotal(parsed?: ParsedTestResult | null): number {
  if (!parsed) return 0
  if (typeof parsed.total === 'number' && parsed.total >= 0) {
    return parsed.total
  }
  return (parsed.passed || 0) + (parsed.failed || 0) + (parsed.errors || 0) + (parsed.skipped || 0)
}

/**
 * Human-readable display label for backend TestFramework enum values.
 */
export function formatFrameworkLabel(framework?: string): string {
  switch ((framework || '').toLowerCase()) {
    case 'pytest':
      return 'Pytest'
    case 'unittest':
      return 'Python Unittest'
    case 'npm_test':
      return 'Node.js (node --test)'
    case 'jest':
      return 'Jest'
    case 'vitest':
      return 'Vitest'
    case 'maven':
      return 'Maven (Surefire)'
    case 'gradle':
      return 'Gradle (JUnit)'
    case 'unknown':
    default:
      return 'Unsupported / Unknown'
  }
}

export interface ValidationOutcomeAlert {
  kind: 'oom' | 'timeout' | 'blocked' | 'incomplete' | 'failed' | 'passed'
  title: string
  detail: string
}

/**
 * Derive authoritative alert classification prioritizing OOM, Timeout, and QualityGateDecision.
 */
export function getValidationOutcomeAlert(
  validation: ValidationResponse | ValidationReportResponse
): ValidationOutcomeAlert {
  if (validation.oom_killed) {
    return {
      kind: 'oom',
      title: 'Sandbox Container Killed by OOM Limit (512 MiB)',
      detail:
        validation.message ||
        'Container exceeded the 512 MiB memory limit (State.OOMKilled=true). Quality gate failed automatically.',
    }
  }
  if (validation.timed_out) {
    return {
      kind: 'timeout',
      title: 'Sandbox Execution Timed Out',
      detail:
        validation.message ||
        'Test execution exceeded the container wall-clock deadline and was terminated. Quality gate failed automatically.',
    }
  }
  if (validation.quality_gate_decision === 'BLOCKED') {
    return {
      kind: 'blocked',
      title: 'Sandbox Execution Blocked',
      detail:
        validation.blocked_reason ||
        validation.message ||
        'Docker sandbox is unavailable or a security policy check blocked execution.',
    }
  }
  if (validation.quality_gate_decision === 'FAILED') {
    return {
      kind: 'failed',
      title: 'Quality Gate Failed',
      detail: validation.message || 'Test failures or sandbox execution errors were detected.',
    }
  }
  if (validation.quality_gate_decision === 'INCOMPLETE') {
    if (validation.framework === 'unknown') {
      return {
        kind: 'incomplete',
        title: 'Unsupported or Unrecognized Test Framework',
        detail:
          validation.message ||
          'No supported framework (Pytest, Unittest, Node, Jest, Vitest, Maven, Gradle) was detected in the execution workspace.',
      }
    }
    return {
      kind: 'incomplete',
      title: 'Quality Gate Incomplete',
      detail:
        validation.message ||
        'Execution was partial or lacked complete test verification evidence.',
    }
  }
  return {
    kind: 'passed',
    title: 'Quality Gate Passed',
    detail: validation.message || 'All sandbox tests passed.',
  }
}
