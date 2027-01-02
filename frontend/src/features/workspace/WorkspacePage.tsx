import React, { useEffect, useState } from 'react'
import { useParams, useNavigate, useSearchParams } from 'react-router-dom'
import {
  ArrowLeft,
  PanelLeftClose,
  PanelLeft,
  PanelRightClose,
  PanelRight,
  Code2,
  Layers,
  Activity,
  FileCode,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { IconButton } from '@/components/ui/IconButton'
import { Tabs } from '@/components/ui/Tabs'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { cn } from '@/lib/utils'
import { WorkspaceFile, DEMO_WORKSPACE_FILES } from './types'
import { FileExplorer } from './FileExplorer'
import { CodeEditor } from './CodeEditor'
import { PlanningTab } from './PlanningTab'
import { ExecutionTab } from './ExecutionTab'
import { AIAssistant } from './AIAssistant'
import {
  ExecutionPlanResponse,
  ExecutionResponse,
  RollbackResponse,
  ValidationReportResponse,
  ValidationResponse,
} from '@/types/api'

export const WorkspacePage: React.FC = () => {
  const { projectId = '' } = useParams()
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const isDemo = false
  const requestedTab = searchParams.get('tab')
  const initialCenterTab =
    requestedTab === 'planning' || requestedTab === 'execution' || requestedTab === 'editor'
      ? requestedTab
      : 'editor'

  // Panel toggles
  const [leftOpen, setLeftOpen] = useState(true)
  const [rightOpen, setRightOpen] = useState(true)

  // Mobile navigation tabs
  const [mobileView, setMobileView] = useState<'files' | 'main' | 'assistant'>('main')

  // Center Tab State: 'editor' | 'planning' | 'execution'
  const [activeCenterTab, setActiveCenterTab] = useState(initialCenterTab)

  // Lifted Workflow States (preserved across tab switches; reset cleanly on projectId change)
  const [activePlan, setActivePlan] = useState<ExecutionPlanResponse | null>(null)
  const [currentExecution, setCurrentExecution] = useState<ExecutionResponse | null>(null)
  const [currentValidation, setCurrentValidation] = useState<
    ValidationResponse | ValidationReportResponse | null
  >(null)
  const [rollbackInfo, setRollbackInfo] = useState<RollbackResponse | null>(null)

  const initialDemoFile = isDemo ? DEMO_WORKSPACE_FILES[0].children?.[0] || null : null

  // Open & Selected Files (never pre-load demo fixtures for real uploaded workspaces)
  const [selectedFile, setSelectedFile] = useState<WorkspaceFile | null>(initialDemoFile)
  const [openFiles, setOpenFiles] = useState<WorkspaceFile[]>(
    initialDemoFile ? [initialDemoFile] : []
  )

  useEffect(() => {
    const nextDemoFile = isDemo ? DEMO_WORKSPACE_FILES[0].children?.[0] || null : null
    const nextTab =
      requestedTab === 'planning' || requestedTab === 'execution' || requestedTab === 'editor'
        ? requestedTab
        : 'editor'
    setActivePlan(null)
    setCurrentExecution(null)
    setCurrentValidation(null)
    setRollbackInfo(null)
    setActiveCenterTab(nextTab)
    setSelectedFile(nextDemoFile)
    setOpenFiles(nextDemoFile ? [nextDemoFile] : [])
  }, [projectId, isDemo, requestedTab])

  const handleSetActivePlan = (nextPlan: ExecutionPlanResponse | null) => {
    if (nextPlan?.plan_id !== activePlan?.plan_id) {
      setCurrentExecution(null)
      setCurrentValidation(null)
      setRollbackInfo(null)
    }
    setActivePlan(nextPlan)
  }

  // Query repository metadata for header context
  const {
    data: repoData,
    isError: isRepoError,
    error: repoError,
  } = useQuery({
    queryKey: ['repository', projectId],
    queryFn: () => api.getRepository(projectId),
    enabled: !isDemo,
    retry: false,
  })

  const {
    data: indexData,
    isFetching: isIndexFetching,
  } = useQuery({
    queryKey: ['code-index', projectId],
    queryFn: () => api.getCodeIndex(projectId),
    enabled: !isDemo && Boolean(repoData?.repository_id),
    retry: false,
  })

  const { data: selectedFileData } = useQuery({
    queryKey: ['repository-file', projectId, selectedFile?.path],
    queryFn: () => api.getRepositoryFile(projectId, selectedFile!.path),
    enabled: !isDemo && Boolean(projectId && selectedFile?.path),
    retry: false,
  })

  const hydratedSelectedFile =
    selectedFile && selectedFileData?.file_path === selectedFile.path
      ? { ...selectedFile, content: selectedFileData.content }
      : selectedFile

  const repoName = repoData?.repository_name || (isDemo ? projectId : 'Repository Workspace')

  const handleSelectFile = (file: WorkspaceFile) => {
    setSelectedFile(file)
    if (!openFiles.some((f) => f.path === file.path)) {
      setOpenFiles((prev) => [...prev, file])
    }
    setActiveCenterTab('editor')
    setMobileView('main')
  }

  const handleCloseFile = (path: string, e: React.MouseEvent) => {
    e.stopPropagation()
    const nextFiles = openFiles.filter((f) => f.path !== path)
    setOpenFiles(nextFiles)
    if (selectedFile?.path === path) {
      setSelectedFile(nextFiles.length > 0 ? nextFiles[nextFiles.length - 1] : null)
    }
  }

  const centerTabs = [
    {
      id: 'editor',
      label: 'Code Editor',
      icon: <Code2 className="w-3.5 h-3.5" />,
    },
    {
      id: 'planning',
      label: 'Planning Council',
      icon: <Layers className="w-3.5 h-3.5" />,
      badge: activePlan ? activePlan.approval_status : undefined,
    },
    {
      id: 'execution',
      label: 'Execution & Quality Gate',
      icon: <Activity className="w-3.5 h-3.5" />,
    },
  ]

  return (
    <div className="h-[calc(100vh-3.5rem)] flex flex-col bg-bg overflow-hidden">
      {/* Workspace Sub-Header Toolbar */}
      <div className="h-10 bg-surface border-b border-border px-3 flex items-center justify-between shrink-0 select-none">
        <div className="flex items-center space-x-2">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => navigate('/projects')}
            leftIcon={<ArrowLeft className="w-3.5 h-3.5" />}
            className="h-7 text-xs px-2"
          >
            Projects
          </Button>
          <span className="text-text-muted">/</span>
          <span className="font-heading text-xs font-bold text-text-primary truncate max-w-[200px]">
            {repoName}
          </span>
          {indexData && (
            <span className="hidden sm:inline-flex items-center px-1.5 py-0.5 rounded bg-bg-secondary border border-border/70 text-[10px] font-mono text-text-secondary">
              {isIndexFetching ? 'Indexing...' : `Indexed (${indexData.total_files_indexed})`}
            </span>
          )}
        </div>

        {/* Center Panel Navigation Tabs */}
        <div className="hidden md:flex items-center">
          <Tabs
            tabs={centerTabs}
            activeTab={activeCenterTab}
            onChange={setActiveCenterTab}
            variant="underline"
          />
        </div>

        {/* Panel Toggles (Desktop) */}
        <div className="hidden md:flex items-center space-x-1">
          <IconButton
            variant="ghost"
            size="sm"
            className="h-7 w-7 text-text-secondary hover:text-text-primary"
            onClick={() => setLeftOpen((prev) => !prev)}
            aria-label="Toggle File Explorer"
          >
            {leftOpen ? <PanelLeftClose className="w-4 h-4" /> : <PanelLeft className="w-4 h-4" />}
          </IconButton>

          <IconButton
            variant="ghost"
            size="sm"
            className="h-7 w-7 text-text-secondary hover:text-text-primary"
            onClick={() => setRightOpen((prev) => !prev)}
            aria-label="Toggle AI Assistant"
          >
            {rightOpen ? <PanelRightClose className="w-4 h-4" /> : <PanelRight className="w-4 h-4" />}
          </IconButton>
        </div>

        {/* Mobile View Switcher */}
        <div className="flex md:hidden items-center space-x-1 bg-bg-secondary p-0.5 rounded">
          <button
            onClick={() => setMobileView('files')}
            className={cn(
              'px-2 py-1 text-xs rounded transition-colors',
              mobileView === 'files' ? 'bg-surface font-medium text-accent' : 'text-text-secondary'
            )}
          >
            Files
          </button>
          <button
            onClick={() => setMobileView('main')}
            className={cn(
              'px-2 py-1 text-xs rounded transition-colors',
              mobileView === 'main' ? 'bg-surface font-medium text-accent' : 'text-text-secondary'
            )}
          >
            Workspace
          </button>
          <button
            onClick={() => setMobileView('assistant')}
            className={cn(
              'px-2 py-1 text-xs rounded transition-colors',
              mobileView === 'assistant' ? 'bg-surface font-medium text-accent' : 'text-text-secondary'
            )}
          >
            Assistant
          </button>
        </div>
      </div>

      {/* 3-Panel Main Workspace Body */}
      <div className="flex-1 flex overflow-hidden min-h-0">
        {/* PANEL 1: Left Repository Explorer */}
        <div
          className={cn(
            'w-full md:w-64 lg:w-72 shrink-0 h-full overflow-hidden transition-all duration-200 border-r border-border',
            leftOpen ? 'block' : 'hidden md:hidden',
            mobileView !== 'files' && 'hidden md:block'
          )}
        >
          <FileExplorer
            key={projectId}
            projectId={projectId}
            selectedFile={selectedFile}
            onSelectFile={handleSelectFile}
          />
        </div>

        {/* PANEL 2: Center Main Working Area */}
        <div
          className={cn(
            'flex-1 flex flex-col bg-bg overflow-hidden min-w-0 h-full',
            mobileView !== 'main' && 'hidden md:flex'
          )}
        >
          {/* Mobile Center Tabs Bar */}
          <div className="md:hidden flex items-center border-b border-border px-2 bg-surface">
            <Tabs
              tabs={centerTabs}
              activeTab={activeCenterTab}
              onChange={setActiveCenterTab}
              variant="underline"
            />
          </div>

          {/* Open Files Tab Bar (Only displayed when active tab is 'editor') */}
          {activeCenterTab === 'editor' && openFiles.length > 0 && (
            <div className="h-9 bg-bg-secondary/70 border-b border-border/80 flex items-center px-2 space-x-1 overflow-x-auto shrink-0 select-none">
              {openFiles.map((file) => {
                const isSelected = selectedFile?.path === file.path
                return (
                  <div
                    key={file.path}
                    onClick={() => setSelectedFile(file)}
                    className={cn(
                      'flex items-center space-x-2 px-3 py-1 text-xs rounded-t transition-colors cursor-pointer border-t-2 border-r border-l',
                      isSelected
                        ? 'bg-surface border-t-accent border-r-border border-l-border text-accent font-medium'
                        : 'border-transparent text-text-secondary hover:text-text-primary hover:bg-surface/50'
                    )}
                  >
                    <FileCode className="w-3.5 h-3.5 shrink-0" />
                    <span className="truncate max-w-[140px]">{file.name}</span>
                    <button
                      type="button"
                      aria-label={`Close ${file.name}`}
                      onClick={(e) => handleCloseFile(file.path, e)}
                      className="p-0.5 rounded-full hover:bg-bg-secondary text-text-muted hover:text-text-primary transition-colors ml-1"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </div>
                )
              })}
            </div>
          )}

          {/* Tab Content Display */}
          <div className="flex-1 overflow-y-auto p-3 sm:p-4 min-h-0">
            {!isDemo && isRepoError ? (
              <div className="max-w-lg mx-auto mt-10 p-6 rounded-card bg-surface border border-status-error/40 text-center space-y-3">
                <h3 className="text-base font-bold text-status-error">
                  Repository Workspace Unavailable
                </h3>
                <p className="text-xs text-text-secondary leading-relaxed">
                  {(repoError as any)?.response?.data?.detail ||
                    `Could not load repository "${projectId}". It may have been removed or the workspace ID is invalid.`}
                </p>
                <div className="pt-2">
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => navigate('/projects')}
                    leftIcon={<ArrowLeft className="w-3.5 h-3.5" />}
                  >
                    Return to Projects
                  </Button>
                </div>
              </div>
            ) : (
              <>
                {activeCenterTab === 'editor' && <CodeEditor file={hydratedSelectedFile} />}

                {activeCenterTab === 'planning' && (
                  <PlanningTab
                    key={projectId}
                    projectId={projectId}
                    activePlan={activePlan}
                    setActivePlan={handleSetActivePlan}
                    onNavigateToExecution={() => setActiveCenterTab('execution')}
                  />
                )}

                {activeCenterTab === 'execution' && (
                  <ExecutionTab
                    key={projectId}
                    projectId={projectId}
                    activePlan={activePlan}
                    onNavigateToPlanning={() => setActiveCenterTab('planning')}
                    currentExecution={currentExecution}
                    setCurrentExecution={setCurrentExecution}
                    currentValidation={currentValidation}
                    setCurrentValidation={setCurrentValidation}
                    rollbackInfo={rollbackInfo}
                    setRollbackInfo={setRollbackInfo}
                  />
                )}
              </>
            )}
          </div>
        </div>

        {/* PANEL 3: Right AI Assistant */}
        <div
          className={cn(
            'w-full md:w-80 lg:w-96 shrink-0 h-full overflow-hidden transition-all duration-200 border-l border-border',
            rightOpen ? 'block' : 'hidden md:hidden',
            mobileView !== 'assistant' && 'hidden md:block'
          )}
        >
          <AIAssistant
            key={projectId}
            projectId={projectId}
            repoName={repoName}
            selectedFile={selectedFile}
          />
        </div>
      </div>
    </div>
  )
}
