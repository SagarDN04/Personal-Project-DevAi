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
} from '@/types/api'

export const apiClient = axios.create({
  baseURL: '',
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 120000,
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

  listRepositories: async (): Promise<RepositoryAnalysisResponse[]> => {
    const { data } = await apiClient.get<RepositoryAnalysisResponse[]>('/api/repository')
    return data
  },

  getRepository: async (repoId: string): Promise<RepositoryAnalysisResponse> => {
    const { data } = await apiClient.get<RepositoryAnalysisResponse>(`/api/repository/${repoId}`)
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
  generatePlan: async (
    repoId: string,
    userRequest: string,
    constraints: string[] = []
  ): Promise<ExecutionPlanResponse> => {
    const { data } = await apiClient.post<ExecutionPlanResponse>(`/api/planning/${repoId}/plan`, {
      request: userRequest,
      constraints,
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
}
