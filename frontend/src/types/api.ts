/**
 * DevPilot AI — TypeScript API Data Contracts
 * Mirroring FastAPI backend Pydantic models.
 */

// --- System & AI Types ---
export interface HealthResponse {
  status: string
  app: string
  version: string
  groq_configured: boolean
  groq_model: string
}

export interface ChatRequest {
  prompt: string
  context?: string
  system_instructions?: string
}

export interface ChatResponse {
  response: string
  model: string
  timestamp: string
}

// --- Repository Types ---
export interface RepositoryAnalysisResponse {
  repository_id: string
  name: string
  status: string
  detected_languages: string[]
  frameworks: string[]
  file_count: number
  total_size_bytes: number
  file_tree: Record<string, any>
  summary: string
  uploaded_at: string
}

export interface RepositoryInfoResponse {
  repository_id: string
  name: string
  file_count: number
  total_size_bytes: number
  detected_languages: string[]
  frameworks: string[]
  uploaded_at: string
}

// --- Code Intelligence Types ---
export interface CodebaseIndexResponse {
  repository_id: string
  total_files: number
  total_functions: number
  total_classes: number
  file_indexes: Record<string, any>
  indexed_at: string
}

// --- Planning Types ---
export interface PlannedTask {
  task_id: string
  title: string
  description: string
  target_file: string
  assigned_agent: string
  prerequisites: string[]
  action_type: string
}

export interface ExecutionPlanResponse {
  plan_id: string
  repository_id: string
  request_classification: {
    category?: string
    confidence?: number
    summary?: string
  }
  initial_analysis?: any
  tasks: PlannedTask[]
  risk_assessment?: {
    overall_risk_level?: string
    identified_risks?: Array<{
      risk_type: string
      severity: string
      description: string
      mitigation?: string
    }>
  }
  status: 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED'
  created_at: string
}

export interface PlanApprovalResponse {
  plan_id: string
  repository_id: string
  status: string
  approved_at: string
  message: string
}

// --- Execution Types ---
export interface ExecutionResponse {
  execution_id: string
  plan_id: string
  repository_id: string
  status: 'PENDING' | 'GENERATING' | 'VALIDATING' | 'APPLYING' | 'COMPLETED' | 'FAILED' | 'PARTIALLY_COMPLETED' | 'ROLLING_BACK' | 'ROLLED_BACK'
  task_results: Array<{
    task_id: string
    task_title?: string
    status: string
    changes_applied: string[]
    error_message?: string
  }>
  files_created: string[]
  files_modified: string[]
  files_deleted: string[]
  total_tasks: number
  completed_tasks: number
  failed_tasks: number
  error_message?: string
  started_at?: string
  completed_at?: string
}

// --- Validation & Quality Gate Types ---
export interface ParsedTestResult {
  passed: number
  failed: number
  errors: number
  skipped: number
  is_complete: boolean
}

export interface ValidationResponse {
  validation_id: string
  repository_id: string
  execution_id: string
  quality_gate_decision: 'PASSED' | 'FAILED' | 'BLOCKED' | 'INCOMPLETE'
  framework: string
  parsed_result: ParsedTestResult
  execution_status: string
  execution_scope: string
  duration_seconds?: number
  created_at: string
  completed_at?: string
  message: string
  llm_explanation?: string
  blocked_reason?: string
}
