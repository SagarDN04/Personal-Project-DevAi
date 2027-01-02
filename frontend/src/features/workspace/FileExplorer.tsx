import React, { useState, useMemo } from 'react'
import {
  Folder,
  FolderOpen,
  FileCode,
  Search,
  ChevronRight,
  ChevronDown,
  RefreshCw,
  AlertTriangle,
  FolderTree,
  FileQuestion,
  FileText,
} from 'lucide-react'
import { Input } from '@/components/ui/Input'
import { Button } from '@/components/ui/Button'
import { Badge } from '@/components/ui/Badge'
import { Skeleton } from '@/components/ui/Skeleton'
import { EmptyState } from '@/components/ui/EmptyState'
import { cn } from '@/lib/utils'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { WorkspaceFile, buildFileTree, DEMO_WORKSPACE_FILES } from './types'

interface FileExplorerProps {
  projectId: string
  selectedFile: WorkspaceFile | null
  onSelectFile: (file: WorkspaceFile) => void
}

export const FileExplorer: React.FC<FileExplorerProps> = ({
  projectId,
  selectedFile,
  onSelectFile,
}) => {
  const queryClient = useQueryClient()
  const [searchTerm, setSearchTerm] = useState('')
  const [expandedFolders, setExpandedFolders] = useState<Record<string, boolean>>({
    app: true,
    'app/core': true,
    tests: true,
    src: true,
  })

  const isDemo = false

  // 1. Fetch real repository metadata from FastAPI: GET /api/repository/{projectId}
  const {
    data: repoData,
    isLoading: isRepoLoading,
    isError: isRepoError,
    error: repoError,
  } = useQuery({
    queryKey: ['repository', projectId],
    queryFn: () => api.getRepository(projectId),
    enabled: !isDemo,
    retry: 1,
  })

  // 2. Fetch real codebase AST index from FastAPI: GET /api/repository/{projectId}/index
  const {
    data: indexData,
    isLoading: isIndexLoading,
  } = useQuery({
    queryKey: ['code-index', projectId],
    queryFn: () => api.getCodeIndex(projectId),
    enabled: !isDemo && Boolean(repoData?.repository_id),
    retry: false,
  })

  // 3. Mutation to trigger AST indexing if not already indexed
  const indexMutation = useMutation({
    mutationFn: () => api.generateCodeIndex(projectId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['code-index', projectId] })
    },
  })

  // 4. Construct file tree
  const fileTree = useMemo<WorkspaceFile[]>(() => {
    if (isDemo) {
      return DEMO_WORKSPACE_FILES
    }

    // If AST index is available, build tree from indexed files
    if (indexData?.files && indexData.files.length > 0) {
      return buildFileTree(indexData.files)
    }

    // Fallback: if repository metadata contains important_files, build partial tree
    if (repoData?.important_files && repoData.important_files.length > 0) {
      return buildFileTree(
        repoData.important_files.map((path: string) => ({
          file_path: path,
        }))
      )
    }

    return []
  }, [isDemo, indexData, repoData])

  // Filter tree based on search
  const filterNodes = (nodes: WorkspaceFile[], term: string): WorkspaceFile[] => {
    if (!term) return nodes
    const lower = term.toLowerCase()

    return nodes
      .map((node) => {
        if (node.type === 'file') {
          return node.name.toLowerCase().includes(lower) ||
            node.path.toLowerCase().includes(lower)
            ? node
            : null
        }

        if (node.children) {
          const filteredChildren = filterNodes(node.children, term)
          if (filteredChildren.length > 0) {
            return { ...node, children: filteredChildren }
          }
        }

        return null
      })
      .filter(Boolean) as WorkspaceFile[]
  }

  const displayedTree = useMemo(() => {
    return filterNodes(fileTree, searchTerm.trim())
  }, [fileTree, searchTerm])

  const toggleFolder = (path: string) => {
    setExpandedFolders((prev) => ({ ...prev, [path]: !prev[path] }))
  }

  const toggleAllFolders = (expand: boolean) => {
    const newExpanded: Record<string, boolean> = {}
    const collectFolders = (nodes: WorkspaceFile[]) => {
      for (const node of nodes) {
        if (node.type === 'folder') {
          newExpanded[node.path] = expand
          if (node.children) collectFolders(node.children)
        }
      }
    }
    collectFolders(fileTree)
    setExpandedFolders(newExpanded)
  }

  const renderTree = (nodes: WorkspaceFile[], depth = 0) => {
    return (
      <div className="space-y-0.5">
        {nodes.map((node) => {
          if (node.type === 'folder') {
            const isExpanded = expandedFolders[node.path] ?? true
            return (
              <div key={node.path}>
                <button
                  type="button"
                  onClick={() => toggleFolder(node.path)}
                  className="w-full flex items-center px-2 py-1 text-xs text-text-secondary hover:text-text-primary hover:bg-bg-secondary/60 rounded transition-colors text-left group"
                  style={{ paddingLeft: `${depth * 12 + 8}px` }}
                >
                  {isExpanded ? (
                    <ChevronDown className="w-3.5 h-3.5 mr-1 text-text-muted shrink-0" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 mr-1 text-text-muted shrink-0" />
                  )}
                  {isExpanded ? (
                    <FolderOpen className="w-3.5 h-3.5 mr-1.5 text-accent shrink-0" />
                  ) : (
                    <Folder className="w-3.5 h-3.5 mr-1.5 text-accent/80 shrink-0" />
                  )}
                  <span className="truncate font-medium">{node.name}</span>
                </button>
                {isExpanded && node.children && renderTree(node.children, depth + 1)}
              </div>
            )
          }

          const isSelected = selectedFile?.path === node.path
          return (
            <button
              key={node.path}
              type="button"
              onClick={() => onSelectFile(node)}
              className={cn(
                'w-full flex items-center justify-between px-2 py-1 text-xs rounded transition-colors text-left group',
                isSelected
                  ? 'bg-accent-subtle text-accent font-medium'
                  : 'text-text-secondary hover:text-text-primary hover:bg-bg-secondary/50'
              )}
              style={{ paddingLeft: `${depth * 12 + 20}px` }}
            >
              <div className="flex items-center min-w-0 mr-2">
                <FileCode
                  className={cn(
                    'w-3.5 h-3.5 mr-1.5 shrink-0',
                    isSelected ? 'text-accent' : 'text-text-muted group-hover:text-text-secondary'
                  )}
                />
                <span className="truncate">{node.name}</span>
              </div>
              {node.lineCount && (
                <span className="text-[10px] text-text-muted font-mono opacity-0 group-hover:opacity-100 transition-opacity">
                  {node.lineCount}L
                </span>
              )}
            </button>
          )
        })}
      </div>
    )
  }

  // Repository Display Name
  const repoName = repoData?.repository_name || (isDemo ? projectId : 'Repository Workspace')

  return (
    <div className="h-full flex flex-col bg-surface border-r border-border min-w-0 select-none">
      {/* Header */}
      <div className="px-3 py-2.5 border-b border-border/80 flex items-center justify-between shrink-0">
        <div className="flex items-center space-x-2 min-w-0">
          <FolderTree className="w-4 h-4 text-accent shrink-0" />
          <span className="font-heading text-xs font-bold text-text-primary truncate">
            {repoName}
          </span>
        </div>
        {isDemo ? (
          <Badge variant="default" size="sm">
            DEMO
          </Badge>
        ) : (
          <Badge variant="accent" size="sm">
            ISOLATED
          </Badge>
        )}
      </div>

      {/* Search and Action Bar */}
      <div className="p-2 border-b border-border/60 space-y-1.5 shrink-0">
        <Input
          placeholder="Filter files..."
          value={searchTerm}
          onChange={(e) => setSearchTerm(e.target.value)}
          leftIcon={<Search className="w-3.5 h-3.5 text-text-muted" />}
          className="h-8 text-xs"
        />
        <div className="flex items-center justify-between text-[11px] text-text-muted px-1">
          <span>{displayedTree.length} items</span>
          <div className="flex items-center space-x-2">
            <button
              onClick={() => toggleAllFolders(true)}
              className="hover:text-text-primary transition-colors"
            >
              Expand
            </button>
            <span>•</span>
            <button
              onClick={() => toggleAllFolders(false)}
              className="hover:text-text-primary transition-colors"
            >
              Collapse
            </button>
          </div>
        </div>
      </div>

      {/* Main Explorer Content Area */}
      <div className="flex-1 overflow-y-auto p-2 min-h-0">
        {/* Loading State */}
        {(isRepoLoading || isIndexLoading) && (
          <div className="space-y-2 p-2">
            <Skeleton className="h-4 w-3/4 rounded" />
            <Skeleton className="h-4 w-1/2 rounded ml-3" />
            <Skeleton className="h-4 w-2/3 rounded ml-3" />
            <Skeleton className="h-4 w-4/5 rounded" />
            <Skeleton className="h-4 w-1/2 rounded ml-3" />
          </div>
        )}

        {/* Error State: Repository Not Found */}
        {isRepoError && (
          <div className="p-4 text-center space-y-3">
            <AlertTriangle className="w-8 h-8 text-status-warning mx-auto" />
            <div className="space-y-1">
              <p className="text-xs font-semibold text-text-primary">
                Repository Unavailable
              </p>
              <p className="text-[11px] text-text-secondary leading-relaxed">
                {(repoError as any)?.response?.data?.detail ||
                  `Workspace ID '${projectId}' was not found in the backend repository storage.`}
              </p>
            </div>
          </div>
        )}

        {/* Index Generation Callout if repository has files but AST index is pending */}
        {!isDemo &&
          !isRepoLoading &&
          !isRepoError &&
          (repoData?.file_count ?? 0) > 0 &&
          (!indexData || indexData.files?.length === 0) && (
            <div className="p-3 mb-2 rounded-card bg-bg-secondary/60 border border-border/80 space-y-2">
              <div className="flex items-center space-x-1.5 text-xs font-medium text-text-primary">
                <FileQuestion className="w-3.5 h-3.5 text-status-info shrink-0" />
                <span>AST Index Not Generated</span>
              </div>
              <p className="text-[11px] text-text-secondary leading-relaxed">
                Generate the AST index to extract functions, classes, and full file hierarchy.
              </p>
              <Button
                variant="outline"
                size="sm"
                className="w-full h-7 text-xs"
                isLoading={indexMutation.isPending}
                onClick={() => indexMutation.mutate()}
                leftIcon={<RefreshCw className="w-3 h-3" />}
              >
                Index Codebase
              </Button>
            </div>
          )}

        {/* Greenfield Callout when repository is an initialized empty folder */}
        {!isDemo && !isRepoLoading && !isRepoError && repoData?.file_count === 0 && (
          <div className="p-3 mb-2 rounded-card bg-accent-subtle/20 border border-accent/30 space-y-1.5">
            <div className="flex items-center space-x-1.5 text-xs font-medium text-text-primary">
              <FolderOpen className="w-3.5 h-3.5 text-accent shrink-0" />
              <span>Empty Project Workspace</span>
            </div>
            <p className="text-[11px] text-text-secondary leading-relaxed">
              This workspace starts empty. Use the Planning Council or AI Assistant to generate initial files from your instructions.
            </p>
          </div>
        )}

        {/* Render Tree */}
        {!isRepoLoading && !isRepoError && displayedTree.length > 0 && (
          renderTree(displayedTree)
        )}

        {/* Empty State when Search yields no results */}
        {!isRepoLoading && !isRepoError && displayedTree.length === 0 && fileTree.length > 0 && (
          <div className="py-8 text-center text-xs text-text-muted">
            No files matching &quot;{searchTerm}&quot;
          </div>
        )}

        {/* Empty State when Repository has no files */}
        {!isRepoLoading && !isRepoError && fileTree.length === 0 && (
          <EmptyState
            icon={<FileText className="w-8 h-8 text-text-muted" />}
            title="No Files Found"
            description="This repository workspace does not contain any scanned files."
          />
        )}
      </div>

      {/* Footer / Summary Info */}
      <div className="px-3 py-2 bg-bg-secondary/40 border-t border-border/60 text-[11px] text-text-muted flex items-center justify-between shrink-0 font-mono">
        <span>{repoData?.file_count ? `${repoData.file_count} files` : 'Files: Ready'}</span>
        <span>{repoData?.languages?.[0] || 'Multi-language'}</span>
      </div>
    </div>
  )
}
