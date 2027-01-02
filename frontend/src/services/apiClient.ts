import axios from 'axios'
import type {
  HealthResponse,
  ChatRequest,
  ChatResponse,
  RepositoryAnalysisResponse,
  CodebaseIndexResponse,
  ExecutionPlanResponse,
  PlanApprovalResponse,
  ExecutionResponse,
  ExecutionStatusResponse,
  RollbackResponse,
  ValidationResponse,
  ValidationReportResponse,
  DeleteResponse,
  BulkDeleteResponse,
  FolderImportFile,
  ProjectTemplateInfo,
  CreateProjectRequest,
  CreateProjectResponse,
  InitEmptyProjectRequest,
  RequirementsAnalyzeResponse,
  FinalizeExecutionResponse,
  AuthTokenResponse,
  UserProfileResponse,
  OrganizationInfo,
  RepositoryFileResponse,
  ConversationHistoryItem,
  ExecutionHistoryEntry,
  ValidationHistoryEntry,
} from '@/types/api'

const AUTH_TOKEN_STORAGE_KEY = 'devpilot_auth_token'

export function getAuthToken(): string | null {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      return window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY)
    }
  } catch {
    // Ignore storage access errors
  }
  return null
}

export function setAuthToken(token: string): void {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token)
    }
  } catch {
    // Ignore storage access errors
  }
}

export function clearAuthToken(): void {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY)
    }
  } catch {
    // Ignore storage access errors
  }
}

export const apiClient = axios.create({
  baseURL: '',
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 120000,
})

apiClient.interceptors.request.use((config) => {
  const token = getAuthToken()
  if (token) {
    config.headers = config.headers || {}
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

export const api = {
  // General & Health
  getHealth: async (): Promise<HealthResponse> => {
    const { data } = await apiClient.get<HealthResponse>('/health')
    return data
  },

  // AI Chat
  sendChatMessage: async (req: ChatRequest): Promise<ChatResponse> => {
    const { data } = await apiClient.post<ChatResponse>('/api/ai/chat', req)
    return data
  },

  // Repository
  uploadRepository: async (file: File): Promise<RepositoryAnalysisResponse> => {
    const formData = new FormData()
    formData.append('file', file)
    const { data } = await apiClient.post<RepositoryAnalysisResponse>(
      '/api/repository/upload',
      formData,
      {
        headers: {
          'Content-Type': 'multipart/form-data',
        },
      }
    )
    return data
  },

  importFolder: async (
    folderName: string,
    files: FolderImportFile[],
    onUploadProgress?: (percent: number) => void,
    skippedIgnoredCount = 0,
    options?: {
      targetDirectory?: string
      projectType?: string
      initialRequirements?: string
    }
  ): Promise<RepositoryAnalysisResponse> => {
    const formData = new FormData()
    formData.append('folder_name', folderName)
    if (skippedIgnoredCount > 0) {
      formData.append('skipped_ignored_count', String(skippedIgnoredCount))
    }
    if (options?.targetDirectory?.trim()) {
      formData.append('target_directory', options.targetDirectory.trim())
    }
    if (options?.projectType?.trim()) {
      formData.append('project_type', options.projectType.trim())
    }
    if (options?.initialRequirements?.trim()) {
      formData.append('initial_requirements', options.initialRequirements.trim())
    }
    for (const entry of files) {
      formData.append('relative_paths', entry.relativePath)
      formData.append('files', entry.file, entry.file.name)
    }

    const { data } = await apiClient.post<RepositoryAnalysisResponse>(
      '/api/repository/import-folder',
      formData,
      {
        headers: {
          'Content-Type': 'multipart/form-data',
        },
        timeout: 300000,
        onUploadProgress: (progressEvent) => {
          if (!onUploadProgress || !progressEvent.total) return
          const percent = Math.min(
            100,
            Math.round((progressEvent.loaded * 100) / progressEvent.total)
          )
          onUploadProgress(percent)
        },
      }
    )
    return data
  },

  listProjectTemplates: async (): Promise<ProjectTemplateInfo[]> => {
    const { data } = await apiClient.get<ProjectTemplateInfo[]>('/api/repository/templates')
    return data
  },

  createProject: async (req: CreateProjectRequest): Promise<CreateProjectResponse> => {
    const { data } = await apiClient.post<CreateProjectResponse>('/api/repository/create', req)
    return data
  },

  initEmptyProject: async (req: InitEmptyProjectRequest): Promise<RepositoryAnalysisResponse> => {
    const { data } = await apiClient.post<RepositoryAnalysisResponse>(
      '/api/repository/init-empty',
      req
    )
    return data
  },

  listRepositories: async (): Promise<RepositoryAnalysisResponse[]> => {
    const { data } = await apiClient.get<RepositoryAnalysisResponse[]>('/api/repository')
    return data
  },

  getRepository: async (repoId: string): Promise<RepositoryAnalysisResponse> => {
    const { data } = await apiClient.get<RepositoryAnalysisResponse>(`/api/repository/${repoId}`)
    return data
  },

  deleteRepository: async (repoId: string): Promise<DeleteResponse> => {
    const { data } = await apiClient.delete<DeleteResponse>(`/api/repository/${repoId}`)
    return data
  },

  bulkDeleteRepositories: async (repositoryIds: string[]): Promise<BulkDeleteResponse> => {
    const timeoutMs = Math.min(600000, Math.max(120000, repositoryIds.length * 250))
    const { data } = await apiClient.delete<BulkDeleteResponse>('/api/repository/bulk', {
      data: { repository_ids: repositoryIds },
      timeout: timeoutMs,
    })
    return data
  },

  // Code Intelligence
  getCodeIndex: async (repoId: string): Promise<CodebaseIndexResponse> => {
    const { data } = await apiClient.get<CodebaseIndexResponse>(`/api/repository/${repoId}/index`)
    return data
  },

  generateCodeIndex: async (repoId: string): Promise<CodebaseIndexResponse> => {
    const { data } = await apiClient.post<CodebaseIndexResponse>(`/api/repository/${repoId}/index`)
    return data
  },

  // Planning
  analyzeRequirements: async (
    repoId: string,
    userRequest: string,
    options?: {
      selectedStack?: string
      clarificationAnswers?: Record<string, string>
    }
  ): Promise<RequirementsAnalyzeResponse> => {
    const { data } = await apiClient.post<RequirementsAnalyzeResponse>(
      `/api/planning/${repoId}/analyze-requirements`,
      {
        request: userRequest,
        selected_stack: options?.selectedStack,
        clarification_answers: options?.clarificationAnswers || {},
      }
    )
    return data
  },

  generatePlan: async (
    repoId: string,
    userRequest: string,
    constraints: string[] = [],
    options?: {
      selectedStack?: string
      clarificationAnswers?: Record<string, string>
    }
  ): Promise<ExecutionPlanResponse> => {
    const { data } = await apiClient.post<ExecutionPlanResponse>(`/api/planning/${repoId}/plan`, {
      request: userRequest,
      constraints,
      selected_stack: options?.selectedStack,
      clarification_answers: options?.clarificationAnswers || {},
    })
    return data
  },

  getPlan: async (repoId: string, planId: string): Promise<ExecutionPlanResponse> => {
    const { data } = await apiClient.get<ExecutionPlanResponse>(`/api/planning/${repoId}/plan/${planId}`)
    return data
  },

  approvePlan: async (repoId: string, planId: string): Promise<PlanApprovalResponse> => {
    const { data } = await apiClient.post<PlanApprovalResponse>(
      `/api/planning/${repoId}/plan/${planId}/approve`
    )
    return data
  },

  // Execution
  executePlan: async (
    repoId: string,
    planId: string,
    confirm: boolean = true,
    notes?: string
  ): Promise<ExecutionResponse> => {
    const { data } = await apiClient.post<ExecutionResponse>(
      `/api/execution/${repoId}/plan/${planId}/execute`,
      {
        confirm_execution: confirm,
        execution_notes: notes,
      }
    )
    return data
  },

  getExecution: async (repoId: string, execId: string): Promise<ExecutionStatusResponse> => {
    const { data } = await apiClient.get<ExecutionStatusResponse>(`/api/execution/${repoId}/${execId}`)
    return data
  },

  rollbackExecution: async (repoId: string, execId: string): Promise<RollbackResponse> => {
    const { data } = await apiClient.post<RollbackResponse>(`/api/execution/${repoId}/${execId}/rollback`)
    return data
  },

  finalizeExecution: async (
    repoId: string,
    execId: string,
    confirmFinalize: boolean = true,
    overwriteConflicts: boolean = false
  ): Promise<FinalizeExecutionResponse> => {
    const { data } = await apiClient.post<FinalizeExecutionResponse>(
      `/api/execution/${repoId}/${execId}/finalize`,
      {
        confirm_finalize: confirmFinalize,
        overwrite_conflicts: overwriteConflicts,
      }
    )
    return data
  },

  // Validation / Quality Gate
  runValidation: async (
    repoId: string,
    execId: string,
    notes?: string
  ): Promise<ValidationResponse> => {
    const { data } = await apiClient.post<ValidationResponse>(
      `/api/validation/${repoId}/${execId}/run`,
      { run_notes: notes }
    )
    return data
  },

  getValidationReport: async (repoId: string, execId: string): Promise<ValidationReportResponse> => {
    const { data } = await apiClient.get<ValidationReportResponse>(
      `/api/validation/${repoId}/${execId}/report`
    )
    return data
  },

  getValidationHistory: async (repoId: string): Promise<ValidationHistoryEntry[]> => {
    const { data } = await apiClient.get<ValidationHistoryEntry[]>(
      `/api/validation/${repoId}/history`
    )
    return data
  },

  getExecutionHistory: async (repoId: string): Promise<ExecutionHistoryEntry[]> => {
    const { data } = await apiClient.get<ExecutionHistoryEntry[]>(
      `/api/execution/${repoId}/history`
    )
    return data
  },

  getRepositoryFile: async (repoId: string, path: string): Promise<RepositoryFileResponse> => {
    const { data } = await apiClient.get<RepositoryFileResponse>(
      `/api/repository/${repoId}/file`,
      { params: { path } }
    )
    return data
  },

  getConversationHistory: async (repoId: string): Promise<ConversationHistoryItem[]> => {
    const { data } = await apiClient.get<ConversationHistoryItem[]>(
      `/api/ai/history/${repoId}`
    )
    return data
  },

  // Authentication & Organizations
  register: async (email: string, username: string, password: string): Promise<AuthTokenResponse> => {
    const { data } = await apiClient.post<AuthTokenResponse>('/api/auth/register', {
      email,
      username,
      password,
    })
    return data
  },

  login: async (email: string, password: string): Promise<AuthTokenResponse> => {
    const { data } = await apiClient.post<AuthTokenResponse>('/api/auth/login', {
      email,
      password,
    })
    return data
  },

  getMe: async (): Promise<UserProfileResponse> => {
    const { data } = await apiClient.get<UserProfileResponse>('/api/auth/me')
    return data
  },

  createOrganization: async (name: string): Promise<OrganizationInfo> => {
    const { data } = await apiClient.post<OrganizationInfo>('/api/auth/organizations', { name })
    return data
  },
}
