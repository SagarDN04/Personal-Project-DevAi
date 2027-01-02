import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { Select } from '@/components/ui/Select'
import { Textarea } from '@/components/ui/Textarea'
import { Modal } from '@/components/ui/Modal'
import { useToast } from '@/components/ui/Toast'
import { api } from '@/services/apiClient'
import type { CreateProjectRequest } from '@/types/api'

export const PROJECT_TEMPLATE_OPTIONS = [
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

export interface CreateProjectModalProps {
  isOpen: boolean
  onClose: () => void
  title?: string
  description?: string
}

export const CreateProjectModal: React.FC<CreateProjectModalProps> = ({
  isOpen,
  onClose,
  title = 'Create New Project',
  description = 'Describe your requirements and select a stack to automatically scaffold starter files, configs, and AST indexing.',
}) => {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { addToast } = useToast()

  const [newProjectName, setNewProjectName] = useState('')
  const [newProjectType, setNewProjectType] = useState('auto')
  const [newProjectDesc, setNewProjectDesc] = useState('')
  const [createError, setCreateError] = useState<string | null>(null)

  const resetState = () => {
    setNewProjectName('')
    setNewProjectType('auto')
    setNewProjectDesc('')
    setCreateError(null)
  }

  const createMutation = useMutation({
    mutationFn: (payload: CreateProjectRequest) => api.createProject(payload),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ['repositories'] })
      addToast({
        title: 'Project Created & AST Indexed',
        message: `Scaffolded ${created.template_label} (${created.created_files.length} files) for ${created.repository_name}.`,
        type: 'success',
      })
      resetState()
      onClose()
      navigate(`/projects/${created.repository_id}/workspace`)
    },
    onError: (err: any) => {
      const detail = err?.response?.data?.detail || 'Could not create and scaffold project.'
      setCreateError(detail)
      addToast({
        title: 'Project Creation Failed',
        message: detail,
        type: 'error',
      })
    },
  })

  const handleClose = () => {
    if (createMutation.isPending) return
    resetState()
    onClose()
  }

  return (
    <Modal isOpen={isOpen} onClose={handleClose} title={title} description={description}>
      <div className="space-y-3.5 py-1">
        <Input
          label="Project Name"
          value={newProjectName}
          onChange={(e) => {
            setNewProjectName(e.target.value)
            setCreateError(null)
          }}
          placeholder="e.g., student-management-system"
          disabled={createMutation.isPending}
        />

        <Select
          id="devpilot-template-select"
          label="Technology Stack / Template"
          value={newProjectType}
          onChange={setNewProjectType}
          options={PROJECT_TEMPLATE_OPTIONS}
          disabled={createMutation.isPending}
        />

        <Textarea
          label="Project Description & Stack Instructions"
          value={newProjectDesc}
          onChange={(e) => setNewProjectDesc(e.target.value)}
          placeholder="e.g., Build a full-stack React + FastAPI application with SQLite database, REST APIs, and pytest tests."
          rows={3}
          disabled={createMutation.isPending}
        />

        {createError && (
          <div
            role="alert"
            className="rounded-input border border-status-error/40 bg-status-error/10 p-3 flex items-start gap-2 text-xs text-status-error"
          >
            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{createError}</span>
          </div>
        )}

        <div className="flex items-center justify-end space-x-2.5 pt-2">
          <Button
            variant="outline"
            size="sm"
            onClick={handleClose}
            disabled={createMutation.isPending}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            size="sm"
            disabled={!newProjectName.trim() || createMutation.isPending}
            isLoading={createMutation.isPending}
            onClick={() => {
              if (!newProjectName.trim()) return
              createMutation.mutate({
                project_name: newProjectName.trim(),
                description: newProjectDesc.trim(),
                project_type: newProjectType,
              })
            }}
            leftIcon={<Sparkles className="w-3.5 h-3.5" />}
          >
            Create & Open
          </Button>
        </div>
      </div>
    </Modal>
  )
}
