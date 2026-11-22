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
  model?: string
  timestamp?: string
}

// --- Repository Types ---
export interface RepositoryAnalysisResponse {
  repository_id: string
  repository_name: string
  name?: string
  status: string
  languages: string[]
  detected_languages?: string[]
  frameworks: string[]
  important_files?: string[]
  file_count: number
  directory_count?: number
  file_tree?: string | Record<string, any> | null
  summary?: string | null
  project_overview?: Record<string, any> | null
  total_size_bytes?: number
  uploaded_at?: string
}

export interface RepositoryInfoResponse {
  repository_id: string
  repository_name: string
  name?: string
  exists?: boolean
  file_count: number
  total_size_bytes?: number
  languages: string[]
  detected_languages?: string[]
  frameworks: string[]
  important_files?: string[]
  status: string
  uploaded_at?: string
}

export interface FileIndexResponse {
  file_path: string
  language: string
  size_bytes: number
  line_count: number
  file_hash: string
  symbols?: string[]
  functions?: any[]
  classes?: any[]
  imports?: any[]
  parsing_status?: string
}

// --- Code Intelligence Types ---
export interface CodebaseIndexResponse {
  repository_id: string
  repository_name?: string
  total_files?: number
  total_files_indexed?: number
  total_lines_of_code?: number
  indexed_languages?: string[]
  total_functions?: number
  total_classes?: number
  total_methods?: number
  files?: FileIndexResponse[]
  file_indexes?: Record<string, any>
  summary?: string | null
  created_at?: string
  indexed_at?: string
}

// --- Planning Types ---
export interface PlanningRequest {
  request: string
  constraints?: string[]
}

export interface PlannedTask {
  task_id: string
  title: string
  description: string
  assigned_agent: string
  priority?: string
  target_files?: string[]
  target_file?: string
  dependencies?: string[]
  prerequisites?: string[]
  estimated_complexity?: string
  expected_outcome?: string
  validation_criteria?: string[]
  action_type?: string
}

export interface RequestClassification {
  request_type?: string
  category?: string
  summary: string
  target_components?: string[]
  confidence?: number
}

export interface RiskItem {
  risk_id?: string
  risk_type?: string
  category?: string
  description: string
  severity: string
  affected_files?: string[]
  suggested_mitigation?: string
  mitigation?: string
}

export interface RiskAssessment {
  overall_risk_level?: string
  identified_risks?: RiskItem[]
  testing_requirements?: string[]
  security_precautions?: string[]
}

export interface ExecutionPlanResponse {
  plan_id: string
  repository_id: string
  user_request?: string
  classification?: RequestClassification
  request_classification?: RequestClassification
  repository_analysis?: any
  initial_analysis?: any
  tasks: PlannedTask[]
  execution_order?: string[][]
  risk_assessment?: RiskAssessment
  approval_status: 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED'
  status?: string
  created_at: string
  approved_at?: string | null
  approval_notes?: string | null
}

export interface PlanApprovalResponse {
  plan_id: string
  repository_id: string
  status: string
  approved_at: string
  message: string
}

// --- Execution Types ---
export interface TaskExecutionResult {
  task_id: string
  task_title?: string
  status: string
  changes_applied?: string[]
  error_message?: string
}

export interface ExecutionResponse {
  execution_id: string
  plan_id: string
  repository_id: string
  status:
    | 'PENDING'
    | 'GENERATING'
    | 'VALIDATING'
    | 'APPLYING'
    | 'COMPLETED'
    | 'FAILED'
    | 'PARTIALLY_COMPLETED'
    | 'ROLLING_BACK'
    | 'ROLLED_BACK'
  task_results?: TaskExecutionResult[]
  files_created: string[]
  files_modified: string[]
  files_deleted: string[]
  total_tasks: number
  completed_tasks: number
  failed_tasks: number
  skipped_tasks?: number
  duration_seconds?: number
  error_message?: string
  rollback_available?: boolean
  started_at?: string
  completed_at?: string
}

// --- Validation & Quality Gate Types ---
export interface ParsedTestResult {
  passed: number
  failed: number
  errors: number
  skipped: number
  total?: number
  is_complete: boolean
}

export interface ValidationResponse {
  validation_id: string
  repository_id: string
  execution_id: string
  quality_gate_decision: 'PASSED' | 'FAILED' | 'BLOCKED' | 'INCOMPLETE'
  decision?: 'PASSED' | 'FAILED' | 'BLOCKED' | 'INCOMPLETE'
  framework: 'pytest' | 'unittest' | 'npm_test' | 'maven' | 'gradle' | 'unknown' | string
  parsed_result: ParsedTestResult
  test_results?: ParsedTestResult
  execution_status?: string
  execution_scope?: string
  duration_seconds?: number
  created_at: string
  completed_at?: string
  message?: string
  llm_explanation?: string
  blocked_reason?: string
}
