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

export interface ChatHistoryMessage {
  role: 'user' | 'assistant'
  content: string
}

export interface ToolExecutionTrace {
  tool: string
  ok: boolean
  detail?: string | null
}

export interface ChatRequest {
  prompt: string
  repository_id?: string
  active_file?: string
  mode?: 'auto' | 'analyze' | 'code'
  history?: ChatHistoryMessage[]
  confirm_destructive?: boolean
  context?: string
  system_instructions?: string
}

export interface ChatResponse {
  response: string
  model?: string
  timestamp?: string
  repository_id?: string | null
  mode_used?: string | null
  accessed_files?: string[]
  modified_files?: string[]
  tools_used?: ToolExecutionTrace[]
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
  imported_file_count?: number | null
  excluded_file_count?: number
  failed_file_count?: number
  indexed_file_count?: number | null
  workspace_init_status?: string
  import_status?: string
  failure_reason?: string | null
  project_mode?: string
  lifecycle_state?: string
  target_directory_configured?: boolean
  target_directory_label?: string | null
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

export interface DeleteResponse {
  success: boolean
  repository_id: string
  message: string
}

export interface FinalizeExecutionResponse {
  execution_id: string
  repository_id: string
  status: 'FINALIZED' | 'CONFLICT_DETECTED' | string
  lifecycle_state: string
  files_written: string[]
  conflicts: string[]
  indexed_file_count: number
  destination_synced: boolean
  target_directory_label?: string | null
  message: string
  generated_files: Array<{ relative_path: string; content: string }>
}

export interface InitEmptyProjectRequest {
  folder_name: string
  target_directory?: string
  project_type?: string
  initial_requirements?: string
}

export interface BulkDeleteRequest {
  repository_ids: string[]
}

export interface BulkDeleteResult {
  repository_id: string
  success: boolean
  message?: string | null
}

export interface BulkDeleteResponse {
  deleted: string[]
  failed: BulkDeleteResult[]
  total_requested: number
  total_deleted: number
  total_failed: number
}

export interface FolderImportFile {
  relativePath: string
  file: File
}

export interface ProjectTemplateInfo {
  template_id: string
  label: string
  description: string
  languages: string[]
  frameworks: string[]
  environment_steps: string[]
}

export interface CreateProjectRequest {
  project_name: string
  description: string
  project_type?: string
  authorize_env_init?: boolean
}

export interface CreateProjectResponse extends RepositoryAnalysisResponse {
  project_type: string
  template_label: string
  created_files: string[]
  indexed_files_count: number
  environment_setup: Record<string, any>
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
  selected_stack?: string
  clarification_answers?: Record<string, string>
  skip_clarification?: boolean
}

export interface ArchitecturePlanSummary {
  category?: string
  complexity?: string
  frontend_stack?: string | null
  backend_stack?: string | null
  database?: string | null
  auth_required?: boolean
  testing_framework?: string
  template_id?: string
  entities?: string[]
  directories?: string[]
  planned_files?: string[]
  file_responsibilities?: Record<string, string>
}

export interface RequirementsAnalyzeResponse {
  repository_id: string
  is_empty_project: boolean
  category: string
  complexity: string
  frontend_stack?: string | null
  backend_stack?: string | null
  database?: string | null
  orm?: string | null
  auth_required: boolean
  auth_mechanism?: string | null
  entities: string[]
  api_features: string[]
  testing_framework: string
  template_id: string
  clarification_needed: boolean
  clarification_questions: string[]
  architecture_plan: ArchitecturePlanSummary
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
  requirements_profile?: Record<string, any> | null
  architecture_plan?: ArchitecturePlanSummary | null
  clarification_questions?: string[]
}

export interface PlanApprovalResponse {
  plan_id: string
  repository_id: string
  status: string
  approved_at: string
  message: string
}

export interface FinalizeExecutionResponse {
  execution_id: string
  repository_id: string
  status: 'FINALIZED' | 'CONFLICT_DETECTED' | string
  lifecycle_state: string
  files_written: string[]
  conflicts: string[]
  indexed_file_count: number
  destination_synced: boolean
  target_directory_label?: string | null
  message: string
  generated_files: Array<{ relative_path: string; content: string }>
}

export interface InitEmptyProjectRequest {
  folder_name: string
  target_directory?: string
  project_type?: string
  initial_requirements?: string
}

// --- Execution Types ---
export interface PatchValidationResult {
  task_id: string
  target_file: string
  change_type: 'CREATE' | 'MODIFY' | 'DELETE' | string
  status: 'VALID' | 'INVALID' | 'REJECTED' | string
  rejection_reason?: string | null
  warnings?: string[]
  validated_at?: string
}

export interface TaskExecutionResult {
  task_id: string
  task_title?: string
  task_type?: string | null
  status:
    | 'PENDING'
    | 'GENERATING'
    | 'VALIDATING'
    | 'APPLYING'
    | 'COMPLETED'
    | 'NO_CHANGES_REQUIRED'
    | 'FAILED'
    | 'SKIPPED'
    | string
  changes_applied?: string[]
  output_summary?: string | null
  accessed_files?: string[]
  tools_used?: Array<{ tool: string; ok: boolean; detail: string }>
  validation_results?: PatchValidationResult[]
  error_message?: string | null
  started_at?: string | null
  completed_at?: string | null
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
  tasks_blocked?: number
  tasks_skipped?: number
  skipped_tasks?: number
  source_repository_ref?: string | null
  execution_workspace_ref?: string | null
  workspace_init_status?: string | null
  files_discovered?: number
  files_inspected?: number
  test_framework_detected?: string | null
  tests_executed?: number
  tests_passed?: number
  tests_failed?: number
  quality_gate_verdict?: string | null
  lifecycle_state?: string | null
  finalization_required?: boolean
  duration_seconds?: number
  error_message?: string | null
  rollback_available?: boolean
  started_at?: string | null
  completed_at?: string | null
}

export interface ExecutionStatusResponse {
  execution_id: string
  plan_id: string
  repository_id: string
  status: ExecutionResponse['status']
  total_tasks: number
  completed_tasks: number
  failed_tasks: number
  files_changed: number
  can_rollback: boolean
  started_at?: string | null
  completed_at?: string | null
}

export interface RollbackResponse {
  execution_id: string
  plan_id: string
  repository_id: string
  rollback_status: 'ROLLED_BACK' | 'PARTIAL_ROLLBACK' | 'ROLLBACK_FAILED' | string
  status?: string | null
  files_restored: string[]
  files_removed: string[]
  errors: string[]
  rolled_back_at: string
  message: string
}

export interface FinalizeExecutionResponse {
  execution_id: string
  repository_id: string
  status: 'FINALIZED' | 'CONFLICT_DETECTED' | string
  lifecycle_state: string
  files_written: string[]
  conflicts: string[]
  indexed_file_count: number
  destination_synced: boolean
  target_directory_label?: string | null
  message: string
  generated_files: Array<{ relative_path: string; content: string }>
}

export interface InitEmptyProjectRequest {
  folder_name: string
  target_directory?: string
  project_type?: string
  initial_requirements?: string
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

export type TestFrameworkId =
  | 'pytest'
  | 'django'
  | 'unittest'
  | 'npm_test'
  | 'jest'
  | 'vitest'
  | 'maven'
  | 'gradle'
  | 'go_test'
  | 'dotnet_test'
  | 'phpunit'
  | 'unknown'
  | string

export interface ValidationResponse {
  validation_id: string
  repository_id: string
  execution_id: string
  quality_gate_decision: 'PASSED' | 'FAILED' | 'BLOCKED' | 'INCOMPLETE'
  decision?: 'PASSED' | 'FAILED' | 'BLOCKED' | 'INCOMPLETE'
  framework: TestFrameworkId
  parsed_result: ParsedTestResult
  test_results?: ParsedTestResult
  execution_status?: string
  execution_scope?: string
  duration_seconds?: number | null
  created_at: string
  completed_at?: string | null
  message?: string
  llm_explanation?: string | null
  blocked_reason?: string | null
  timed_out?: boolean
  oom_killed?: boolean
}

export interface ValidationReportResponse extends ValidationResponse {
  command?: string[]
  exit_code?: number | null
  timed_out: boolean
  oom_killed: boolean
  stdout: string
  stderr: string
  run_notes?: string | null
  docker_image?: string | null
}

export interface OrganizationInfo {
  organization_id: string
  name: string
  slug: string
  role: string
}

export interface UserProfileResponse {
  user_id: string
  email: string
  username: string
  organizations: OrganizationInfo[]
}

export interface AuthTokenResponse {
  access_token: string
  token_type: string
  user: UserProfileResponse
}

export interface RepositoryFileResponse {
  repository_id: string
  file_path: string
  size_bytes: number
  truncated: boolean
  content: string
}

export interface ConversationHistoryItem {
  id: string
  sender: 'user' | 'assistant'
  text: string
  mode_used?: string | null
  accessed_files?: string[]
  modified_files?: string[]
  created_at?: string
}

export interface ExecutionHistoryEntry {
  execution_id: string
  repository_id: string
  plan_id: string
  status: string
  total_tasks: number
  completed_tasks: number
  failed_tasks: number
  files_changed: number
  error_message?: string | null
  started_at: string
  completed_at?: string | null
}

export interface ValidationHistoryEntry {
  validation_id: string
  repository_id: string
  execution_id: string
  decision: string
  framework: string
  passed: number
  failed: number
  errors: number
  duration_seconds: number
  created_at: string
  completed_at?: string | null
}
