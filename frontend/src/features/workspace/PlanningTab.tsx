import React, { useEffect, useState } from 'react'
import {
  Layers,
  Sparkles,
  CheckCircle2,
  FileCode,
  ShieldAlert,
  ArrowRight,
  ListTodo,
  Compass,
  HelpCircle,
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { Card } from '@/components/ui/Card'
import { Textarea } from '@/components/ui/Textarea'
import { Input } from '@/components/ui/Input'
import { Select } from '@/components/ui/Select'
import { LoadingState } from '@/components/ui/LoadingState'
import { useToast } from '@/components/ui/Toast'
import { useMutation } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { consumeInitialProjectSetup } from '@/features/projects/localDirectoryStore'
import type {
  ExecutionPlanResponse,
  RequirementsAnalyzeResponse,
} from '@/types/api'

const STACK_OPTIONS = [
  { id: 'auto', label: 'Auto-detect from requirements' },
  { id: 'react_fastapi', label: 'React + FastAPI (Full-Stack)' },
  { id: 'react_typescript', label: 'React + TypeScript (Vite)' },
  { id: 'nextjs_app', label: 'Next.js + Node.js' },
  { id: 'vue_vite', label: 'Vue 3 + TypeScript' },
  { id: 'angular_app', label: 'Angular + TypeScript' },
  { id: 'python_fastapi', label: 'Python + FastAPI' },
  { id: 'python_django', label: 'Python + Django' },
  { id: 'python_flask', label: 'Python + Flask' },
  { id: 'node_express', label: 'Node.js + Express' },
  { id: 'java_spring_boot', label: 'Java + Spring Boot' },
  { id: 'csharp_dotnet', label: 'C# + .NET' },
  { id: 'go_service', label: 'Go REST Service' },
  { id: 'php_laravel', label: 'PHP + Laravel' },
]

interface PlanningTabProps {
  projectId: string
  activePlan: ExecutionPlanResponse | null
  setActivePlan: (plan: ExecutionPlanResponse | null) => void
  onNavigateToExecution: () => void
}

export const PlanningTab: React.FC<PlanningTabProps> = ({
  projectId,
  activePlan,
  setActivePlan,
  onNavigateToExecution,
}) => {
  const { addToast } = useToast()
  const [taskPrompt, setTaskPrompt] = useState('')
  const [constraintsText, setConstraintsText] = useState('')
  const [selectedStack, setSelectedStack] = useState('auto')
  const [analysisResult, setAnalysisResult] = useState<RequirementsAnalyzeResponse | null>(null)
  const [clarificationAnswers, setClarificationAnswers] = useState<Record<string, string>>({})

  useEffect(() => {
    const setup = consumeInitialProjectSetup(projectId)
    if (setup) {
      if (setup.requirements) setTaskPrompt(setup.requirements)
      if (setup.selectedStack) setSelectedStack(setup.selectedStack)
    }
  }, [projectId])

  // 0. Analyze Requirements & Architecture
  const analyzeReqMutation = useMutation({
    mutationFn: async () => {
      return api.analyzeRequirements(projectId, taskPrompt.trim(), {
        selectedStack: selectedStack !== 'auto' ? selectedStack : undefined,
        clarificationAnswers,
      })
    },
    onSuccess: (res) => {
      setAnalysisResult(res)
      addToast({
        title: res.clarification_needed ? 'Clarification Recommended' : 'Architecture Blueprint Ready',
        message: res.clarification_needed
          ? `Detected ${res.clarification_questions.length} architectural question(s) before planning.`
          : `Analyzed ${res.architecture_plan?.category || res.category} (${
              res.architecture_plan?.template_id || res.template_id
            }) with ${res.architecture_plan?.planned_files?.length || 0} planned files.`,
        type: res.clarification_needed ? 'warning' : 'success',
      })
    },
    onError: (err: any) => {
      addToast({
        title: 'Requirements Analysis Failed',
        message: err.response?.data?.detail || 'Could not analyze project requirements.',
        type: 'error',
      })
    },
  })

  // 1. Plan Generation Mutation: POST /api/planning/{projectId}/plan
  const generatePlanMutation = useMutation({
    mutationFn: async () => {
      const constraints = constraintsText
        .split('\n')
        .map((c) => c.trim())
        .filter(Boolean)

      return api.generatePlan(projectId, taskPrompt.trim(), constraints, {
        selectedStack: selectedStack !== 'auto' ? selectedStack : undefined,
        clarificationAnswers,
      })
    },
    onSuccess: (plan) => {
      setActivePlan(plan)
      if (plan.clarification_questions && plan.clarification_questions.length > 0 && !analysisResult) {
        addToast({
          title: 'Plan Generated (Clarifications Noted)',
          message: `Generated ${plan.tasks?.length || 0} tasks; review optional clarification notes below.`,
          type: 'warning',
        })
        return
      }
      addToast({
        title: 'Plan Generated',
        message: `Supervisor generated plan ${plan.plan_id.slice(0, 8)} with ${
          plan.tasks?.length || 0
        } tasks.`,
        type: 'success',
      })
    },
    onError: (err: any) => {
      addToast({
        title: 'Plan Generation Failed',
        message: err.response?.data?.detail || 'Could not generate engineering plan.',
        type: 'error',
      })
    },
  })

  // 2. Plan Approval Mutation: POST /api/planning/{projectId}/plan/{planId}/approve
  const approvePlanMutation = useMutation({
    mutationFn: (planId: string) => api.approvePlan(projectId, planId),
    onSuccess: (approvalRes) => {
      if (activePlan) {
        setActivePlan({
          ...activePlan,
          approval_status: 'APPROVED',
          approved_at: approvalRes.approved_at,
        })
      }
      addToast({
        title: 'Plan Authorized',
        message: 'Plan marked as APPROVED. Ready for code generation and sandbox execution.',
        type: 'success',
      })
    },
    onError: (err: any) => {
      addToast({
        title: 'Approval Failed',
        message: err.response?.data?.detail || 'Could not record plan authorization.',
        type: 'error',
      })
    },
  })

  const handleGenerate = (e: React.FormEvent) => {
    e.preventDefault()
    if (!taskPrompt.trim() || generatePlanMutation.isPending) return
    generatePlanMutation.mutate()
  }

  return (
    <div className="max-w-4xl mx-auto space-y-6 pb-12 animate-in fade-in duration-150">
      {/* Header Banner */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-border/80 pb-4">
        <div>
          <div className="flex items-center space-x-2">
            <Layers className="w-5 h-5 text-accent" />
            <h2 className="text-lg font-bold font-heading text-text-primary">
              Multi-Agent Planning Council
            </h2>
          </div>
          <p className="text-xs text-text-secondary mt-1">
            Supervisor, Code Analyst, Planning Agent, and Risk Analyzer decompose requirements into topologically sorted Kahn DAG execution stages.
          </p>
        </div>

        {activePlan && (
          <Badge
            variant={activePlan.approval_status === 'APPROVED' ? 'success' : 'accent'}
            size="md"
          >
            {activePlan.approval_status}
          </Badge>
        )}
      </div>

      {/* Task Request Input Form */}
      <Card className="p-5 bg-surface border border-border shadow-subtle space-y-4">
        <div className="flex items-center space-x-2">
          <ListTodo className="w-4 h-4 text-accent" />
          <h3 className="text-sm font-bold text-text-primary">
            Declare Engineering Task
          </h3>
        </div>

        <form onSubmit={handleGenerate} className="space-y-3.5">
          <Textarea
            label="What feature or fix do you want to implement?"
            value={taskPrompt}
            onChange={(e) => setTaskPrompt(e.target.value)}
            placeholder="e.g., Add JWT authentication and token verification to API with unit test coverage..."
            rows={3}
            disabled={generatePlanMutation.isPending}
            required
            hint="Provide technical requirements, target behaviors, or bug descriptions."
          />

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Input
              label="Technical Constraints (optional)"
              value={constraintsText}
              onChange={(e) => setConstraintsText(e.target.value)}
              placeholder="e.g. Preserve existing endpoints, Use pytest, Non-blocking async"
              disabled={generatePlanMutation.isPending || analyzeReqMutation.isPending}
              hint="Specific engineering constraints or libraries the agent council must adhere to."
            />

            <Select
              id="planning-stack-select"
              label="Preferred Technology Stack (optional)"
              value={selectedStack}
              onChange={setSelectedStack}
              options={STACK_OPTIONS}
              disabled={generatePlanMutation.isPending || analyzeReqMutation.isPending}
              hint="Auto-detects from your prompt or forces a target ecosystem for new projects."
            />
          </div>

          <div className="flex flex-wrap justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              size="md"
              isLoading={analyzeReqMutation.isPending}
              disabled={
                generatePlanMutation.isPending ||
                analyzeReqMutation.isPending ||
                !taskPrompt.trim()
              }
              onClick={() => analyzeReqMutation.mutate()}
              leftIcon={<Compass className="w-4 h-4" />}
            >
              Analyze Architecture
            </Button>
            <Button
              type="submit"
              variant="primary"
              size="md"
              isLoading={generatePlanMutation.isPending}
              disabled={
                generatePlanMutation.isPending ||
                analyzeReqMutation.isPending ||
                !taskPrompt.trim()
              }
              leftIcon={<Sparkles className="w-4 h-4" />}
            >
              Generate Execution Plan
            </Button>
          </div>
        </form>
      </Card>

      {/* Architecture Blueprint & Clarification Panel */}
      {(analysisResult?.architecture_plan || activePlan?.architecture_plan) &&
        !generatePlanMutation.isPending && (() => {
          const arch = analysisResult?.architecture_plan || activePlan?.architecture_plan
          if (!arch) return null
          const questions = analysisResult?.clarification_questions || activePlan?.clarification_questions || []
          const responsibilities = arch.file_responsibilities || {}
          return (
            <Card className="p-5 bg-surface border border-border space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-3">
                <div className="flex items-center space-x-2">
                  <Compass className="w-4 h-4 text-accent" />
                  <h4 className="text-sm font-bold text-text-primary">
                    Generated Architecture Blueprint
                  </h4>
                </div>
                <div className="flex items-center gap-2">
                  {arch.category && (
                    <Badge variant="accent" size="sm">
                      {arch.category}
                    </Badge>
                  )}
                  {arch.complexity && (
                    <Badge variant="default" size="sm">
                      {arch.complexity}
                    </Badge>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60">
                  <span className="text-[10px] text-text-muted uppercase block">Frontend</span>
                  <span className="font-mono font-semibold text-text-primary">
                    {arch.frontend_stack || 'None'}
                  </span>
                </div>
                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60">
                  <span className="text-[10px] text-text-muted uppercase block">Backend</span>
                  <span className="font-mono font-semibold text-text-primary">
                    {arch.backend_stack || 'None'}
                  </span>
                </div>
                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60">
                  <span className="text-[10px] text-text-muted uppercase block">Database</span>
                  <span className="font-mono font-semibold text-text-primary">
                    {arch.database || 'None'}
                  </span>
                </div>
                <div className="p-2.5 rounded bg-bg-secondary/40 border border-border/60">
                  <span className="text-[10px] text-text-muted uppercase block">Test Suite</span>
                  <span className="font-mono font-semibold text-text-primary">
                    {arch.testing_framework || 'Auto'}
                  </span>
                </div>
              </div>

              {arch.directories && arch.directories.length > 0 && (
                <div className="space-y-1.5">
                  <span className="text-[11px] font-semibold text-text-secondary block">
                    Planned Directories ({arch.directories.length})
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {arch.directories.map((dir: string) => (
                      <span
                        key={dir}
                        className="px-2 py-0.5 rounded bg-bg-secondary border border-border/70 font-mono text-[11px] text-text-primary"
                      >
                        {dir}/
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {arch.planned_files && arch.planned_files.length > 0 && (
                <div className="space-y-1.5">
                  <span className="text-[11px] font-semibold text-text-secondary block">
                    Module Responsibilities ({arch.planned_files.length} files)
                  </span>
                  <div className="max-h-40 overflow-y-auto space-y-1 pr-1">
                    {arch.planned_files.map((filePath: string) => (
                      <div
                        key={filePath}
                        className="flex items-center justify-between gap-3 px-2.5 py-1.5 rounded bg-bg-secondary/30 border border-border/40 text-[11px]"
                      >
                        <span className="font-mono text-text-primary truncate">{filePath}</span>
                        <span className="text-text-muted truncate">
                          {responsibilities[filePath] || 'Generated module'}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {questions.length > 0 && (
                <div className="p-3 rounded-card bg-status-warning/10 border border-status-warning/30 space-y-2.5">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-status-warning">
                    <HelpCircle className="w-4 h-4 shrink-0" />
                    <span>Optional Architectural Clarifications</span>
                  </div>
                  {questions.map((questionText: string, qIdx: number) => {
                    const key = `clarification_${qIdx + 1}`
                    return (
                      <div key={key} className="space-y-1">
                        <p className="text-xs text-text-primary">{questionText}</p>
                        <Input
                          placeholder="Provide clarification preference (optional)..."
                          value={clarificationAnswers[key] || ''}
                          onChange={(e) =>
                            setClarificationAnswers((prev) => ({
                              ...prev,
                              [key]: e.target.value,
                            }))
                          }
                          className="h-8 text-xs"
                        />
                      </div>
                    )
                  })}
                </div>
              )}
            </Card>
          )
        })()}

      {/* Loading Indicator */}
      {generatePlanMutation.isPending && (
        <Card className="p-8 text-center bg-surface border border-border">
          <LoadingState message="Planning Council is convening: Supervisor decomposing tasks, Analyst inspecting AST symbols, and Risk Analyzer calculating impact..." />
        </Card>
      )}

      {/* Active Plan Presentation */}
      {activePlan && !generatePlanMutation.isPending && (
        <div className="space-y-5">
          {/* Plan Summary Card */}
          <Card className="p-5 bg-surface border border-border space-y-3">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-border/60 pb-3">
              <div>
                <span className="font-mono text-xs text-text-muted">
                  PLAN ID: {activePlan.plan_id}
                </span>
                <h4 className="text-base font-bold text-text-primary mt-0.5">
                  {activePlan.classification?.summary || activePlan.request_classification?.summary || activePlan.user_request || 'Engineering Implementation Plan'}
                </h4>
              </div>

              <div className="flex items-center space-x-2 shrink-0">
                {activePlan.classification?.request_type && (
                  <Badge variant="default" size="sm">
                    {activePlan.classification.request_type}
                  </Badge>
                )}
                <span className="text-[11px] text-text-muted font-mono">
                  {new Date(activePlan.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                </span>
              </div>
            </div>

            {/* Architecture Overview */}
            {activePlan.repository_analysis?.existing_architecture && (
              <div className="p-3 bg-bg-secondary/50 rounded text-xs text-text-secondary leading-relaxed border border-border/40">
                <span className="font-semibold text-text-primary block mb-1">
                  Analyst Architecture Notes:
                </span>
                {activePlan.repository_analysis.existing_architecture}
              </div>
            )}
          </Card>

          {/* Planned Tasks List */}
          <div className="space-y-3">
            <div className="flex items-center justify-between px-1">
              <h4 className="text-sm font-bold text-text-primary">
                Planned Tasks ({activePlan.tasks?.length || 0})
              </h4>
              <span className="text-[11px] text-text-muted font-mono">
                Topological Order
              </span>
            </div>

            <div className="space-y-2.5">
              {activePlan.tasks?.map((task, idx) => {
                const targetFiles = task.target_files || (task.target_file ? [task.target_file] : [])
                return (
                  <div
                    key={task.task_id || idx}
                    className="p-4 rounded-card bg-surface border border-border hover:border-accent/40 transition-colors space-y-2.5 shadow-subtle"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="space-y-1">
                        <div className="flex items-center space-x-2">
                          <span className="font-mono text-xs font-bold text-accent">
                            {task.task_id}
                          </span>
                          <span className="text-xs font-semibold text-text-primary">
                            {task.title}
                          </span>
                        </div>
                        <p className="text-xs text-text-secondary leading-relaxed">
                          {task.description}
                        </p>
                      </div>

                      <div className="flex flex-col items-end gap-1.5 shrink-0">
                        <Badge
                          variant={task.priority === 'HIGH' || task.priority === 'CRITICAL' ? 'warning' : 'default'}
                          size="sm"
                        >
                          {task.priority || 'MEDIUM'}
                        </Badge>
                        <span className="text-[10px] text-text-muted font-mono">
                          Complexity: {task.estimated_complexity || 'MED'}
                        </span>
                      </div>
                    </div>

                    <div className="pt-2 border-t border-border/50 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                      <div className="flex flex-wrap items-center gap-2 text-text-secondary font-mono">
                        <div className="flex items-center space-x-1.5">
                          <FileCode className="w-3.5 h-3.5 text-accent shrink-0" />
                          <span>Targets: {targetFiles.join(', ') || 'Global'}</span>
                        </div>
                        {task.dependencies && task.dependencies.length > 0 && (
                          <Badge variant="default" size="sm">
                            Depends on: {task.dependencies.join(', ')}
                          </Badge>
                        )}
                      </div>
                      <Badge variant="info" size="sm">
                        Agent: {task.assigned_agent}
                      </Badge>
                    </div>

                    {task.expected_outcome && (
                      <div className="text-[11px] text-status-success font-medium bg-status-success/10 px-2.5 py-1 rounded border border-status-success/20">
                        Outcome: {task.expected_outcome}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </div>

          {/* Risk Assessment */}
          {activePlan.risk_assessment && (
            <Card className="p-4 bg-surface border border-border space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center space-x-2">
                  <ShieldAlert className="w-4 h-4 text-status-warning" />
                  <h4 className="text-xs font-bold text-text-primary">
                    Risk Assessment & Safety Precautions
                  </h4>
                </div>
                <Badge
                  variant={activePlan.risk_assessment.overall_risk_level === 'HIGH' ? 'error' : 'warning'}
                  size="sm"
                >
                  RISK: {activePlan.risk_assessment.overall_risk_level || 'LOW'}
                </Badge>
              </div>

              {activePlan.risk_assessment.identified_risks && activePlan.risk_assessment.identified_risks.length > 0 && (
                <div className="space-y-1.5">
                  {activePlan.risk_assessment.identified_risks.map((risk, i) => (
                    <div
                      key={i}
                      className="p-2.5 rounded bg-bg-secondary/50 text-[11px] space-y-1 border border-border/50"
                    >
                      <div className="flex items-center justify-between font-semibold text-text-primary">
                        <span>{risk.category || risk.risk_type || 'Safety Check'}</span>
                        <span className="text-status-warning uppercase text-[10px]">
                          {risk.severity}
                        </span>
                      </div>
                      <p className="text-text-secondary">{risk.description}</p>
                      {(risk.suggested_mitigation || risk.mitigation) && (
                        <p className="text-status-success text-[10px]">
                          Mitigation: {risk.suggested_mitigation || risk.mitigation}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </Card>
          )}

          {/* Plan Approval & Action Footer */}
          <div className="p-4 rounded-card bg-surface-elevated border border-border flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div className="space-y-1">
              <h5 className="text-xs font-bold text-text-primary">
                Human-in-the-Loop Quality Gate
              </h5>
              <p className="text-[11px] text-text-secondary">
                {activePlan.approval_status === 'APPROVED'
                  ? 'Plan is authorized. Safe code generation can proceed in the Execution tab.'
                  : 'Review the tasks above. Plan must be explicitly approved before any code modifications occur.'}
              </p>
            </div>

            <div className="flex items-center space-x-3 shrink-0">
              {activePlan.approval_status !== 'APPROVED' ? (
                <Button
                  variant="primary"
                  size="md"
                  isLoading={approvePlanMutation.isPending}
                  disabled={approvePlanMutation.isPending}
                  onClick={() => approvePlanMutation.mutate(activePlan.plan_id)}
                  leftIcon={<CheckCircle2 className="w-4 h-4" />}
                >
                  Approve Plan
                </Button>
              ) : (
                <Button
                  variant="primary"
                  size="md"
                  onClick={onNavigateToExecution}
                  rightIcon={<ArrowRight className="w-4 h-4" />}
                >
                  Proceed to Execution
                </Button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
