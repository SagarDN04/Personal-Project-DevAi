import React, { useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import {
  Folder,
  FileCode,
  ChevronRight,
  ChevronDown,
  Send,
  Bot,
  ShieldCheck,
  Layers,
  Code2,
  ArrowLeft,
  PanelLeftClose,
  PanelRightClose,
} from 'lucide-react'
import { Button } from '@/components/ui/Button'
import { IconButton } from '@/components/ui/IconButton'
import { Badge } from '@/components/ui/Badge'
import { Tabs } from '@/components/ui/Tabs'
import { useQuery, useMutation } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { cn } from '@/lib/utils'

interface FileTreeItem {
  name: string
  type: 'file' | 'folder'
  path: string
  children?: FileTreeItem[]
  content?: string
  language?: string
}

// Fallback project files structure for workspace demonstration
const DEFAULT_WORKSPACE_FILES: FileTreeItem[] = [
  {
    name: 'app',
    type: 'folder',
    path: 'app',
    children: [
      {
        name: 'main.py',
        type: 'file',
        path: 'app/main.py',
        language: 'python',
        content: `"""FastAPI Application Main Entrypoint"""
from fastapi import FastAPI
from app.api.routes import auth, users

app = FastAPI(title="Auth Microservice", version="1.0.0")

app.include_router(auth.router, prefix="/api/auth", tags=["Auth"])
app.include_router(users.router, prefix="/api/users", tags=["Users"])

@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "auth-microservice"}
`,
      },
      {
        name: 'core',
        type: 'folder',
        path: 'app/core',
        children: [
          {
            name: 'security.py',
            type: 'file',
            path: 'app/core/security.py',
            language: 'python',
            content: `"""JWT Security & Token Verification"""
from datetime import datetime, timedelta
import jwt

SECRET_KEY = "devpilot-demo-secret-key-change-in-prod"
ALGORITHM = "HS256"

def create_access_token(data: dict, expires_delta: timedelta = None):
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
`,
          },
        ],
      },
    ],
  },
  {
    name: 'tests',
    type: 'folder',
    path: 'tests',
    children: [
      {
        name: 'test_security.py',
        type: 'file',
        path: 'tests/test_security.py',
        language: 'python',
        content: `"""Pytest Security Test Cases"""
import pytest
from app.core.security import create_access_token

def test_token_creation():
    token = create_access_token({"sub": "developer@devpilot.ai"})
    assert token is not None
    assert len(token) > 20
`,
      },
    ],
  },
  {
    name: 'README.md',
    type: 'file',
    path: 'README.md',
    language: 'markdown',
    content: `# Auth Microservice\n\nAnalyzed and managed by DevPilot AI.\nIncludes JWT validation and Docker sandbox testing.`,
  },
]

export const WorkspacePage: React.FC = () => {
  const { projectId = 'demo-auth-service' } = useParams()
  const navigate = useNavigate()

  // Layout panel toggles
  const [leftOpen, setLeftOpen] = useState(true)
  const [rightOpen, setRightOpen] = useState(true)
  const [mobileTab, setMobileTab] = useState<'files' | 'editor' | 'ai'>('editor')

  // Center panel tabs
  const [activeCenterTab, setActiveCenterTab] = useState('editor')
  const [selectedFile, setSelectedFile] = useState<FileTreeItem>(
    DEFAULT_WORKSPACE_FILES[0].children![0]
  )
  const [openFiles, setOpenFiles] = useState<FileTreeItem[]>([
    DEFAULT_WORKSPACE_FILES[0].children![0],
    DEFAULT_WORKSPACE_FILES[0].children![1].children![0],
  ])
  const [expandedFolders, setExpandedFolders] = useState<Record<string, boolean>>({
    app: true,
    'app/core': true,
    tests: true,
  })

  // AI Assistant Chat State
  const [chatInput, setChatInput] = useState('')
  const [messages, setMessages] = useState<Array<{ sender: 'user' | 'assistant'; text: string; time: string }>>([
    {
      sender: 'assistant',
      text: `Hello! I have loaded the repository context for '${projectId}'. How can I assist with code analysis, planning, or sandbox validation?`,
      time: 'Just now',
    },
  ])

  // Try fetching real repository data from backend if this is a real uploaded repo UUID
  const { data: repoData } = useQuery({
    queryKey: ['repository', projectId],
    queryFn: () => api.getRepository(projectId),
    enabled: Boolean(projectId && projectId.length > 20),
    retry: false,
  })

  // Real AI chat mutation
  const chatMutation = useMutation({
    mutationFn: (prompt: string) =>
      api.sendChatMessage({
        prompt,
        context: `Target repository: ${projectId}. Active file: ${selectedFile?.path || 'none'}.`,
        system_instructions: 'You are DevPilot AI, an autonomous software engineering assistant. Be concise, precise, and helpful.',
      }),
    onSuccess: (data) => {
      setMessages((prev) => [
        ...prev,
        { sender: 'assistant', text: data.response, time: 'Just now' },
      ])
    },
    onError: (err: any) => {
      setMessages((prev) => [
        ...prev,
        {
          sender: 'assistant',
          text: `[System Notice] Standby mode: ${err.response?.data?.detail || 'Could not connect to Groq backend.'}`,
          time: 'Just now',
        },
      ])
    },
  })

  const handleSendMessage = () => {
    if (!chatInput.trim()) return
    const text = chatInput.trim()
    setMessages((prev) => [...prev, { sender: 'user', text, time: 'Just now' }])
    setChatInput('')
    chatMutation.mutate(text)
  }

  const toggleFolder = (path: string) => {
    setExpandedFolders((prev) => ({ ...prev, [path]: !prev[path] }))
  }

  const handleOpenFile = (file: FileTreeItem) => {
    setSelectedFile(file)
    if (!openFiles.some((f) => f.path === file.path)) {
      setOpenFiles([...openFiles, file])
    }
    setActiveCenterTab('editor')
  }

  const closeFile = (path: string, e: React.MouseEvent) => {
    e.stopPropagation()
    const updated = openFiles.filter((f) => f.path !== path)
    setOpenFiles(updated)
    if (selectedFile?.path === path && updated.length > 0) {
      setSelectedFile(updated[updated.length - 1])
    }
  }

  const renderFileTree = (items: FileTreeItem[], depth = 0) => {
    return (
      <div className="space-y-0.5">
        {items.map((item) => {
          if (item.type === 'folder') {
            const isExpanded = expandedFolders[item.path]
            return (
              <div key={item.path}>
                <button
                  onClick={() => toggleFolder(item.path)}
                  className="w-full flex items-center px-2 py-1 text-xs text-text-secondary hover:text-text-primary hover:bg-bg-secondary/60 rounded transition-colors text-left"
                  style={{ paddingLeft: `${depth * 12 + 8}px` }}
                >
                  {isExpanded ? (
                    <ChevronDown className="w-3.5 h-3.5 mr-1 text-text-muted shrink-0" />
                  ) : (
                    <ChevronRight className="w-3.5 h-3.5 mr-1 text-text-muted shrink-0" />
                  )}
                  <Folder className="w-3.5 h-3.5 mr-1.5 text-accent/80 shrink-0" />
                  <span className="truncate">{item.name}</span>
                </button>
                {isExpanded && item.children && renderFileTree(item.children, depth + 1)}
              </div>
            )
          }

          const isSelected = selectedFile?.path === item.path
          return (
            <button
              key={item.path}
              onClick={() => handleOpenFile(item)}
              className={cn(
                'w-full flex items-center px-2 py-1 text-xs rounded transition-colors text-left',
                isSelected
                  ? 'bg-accent-subtle text-accent font-medium'
                  : 'text-text-secondary hover:text-text-primary hover:bg-bg-secondary/60'
              )}
              style={{ paddingLeft: `${depth * 12 + 20}px` }}
            >
              <FileCode className="w-3.5 h-3.5 mr-1.5 text-text-muted shrink-0" />
              <span className="truncate">{item.name}</span>
            </button>
          )
        })}
      </div>
    )
  }

  const centerTabs = [
    { id: 'editor', label: 'Code Editor', icon: <Code2 className="w-3.5 h-3.5" /> },
    { id: 'planning', label: 'Planning Council', icon: <Layers className="w-3.5 h-3.5" />, badge: '4' },
    { id: 'validation', label: 'Quality Gate & Tests', icon: <ShieldCheck className="w-3.5 h-3.5" /> },
  ]

  return (
    <div className="flex flex-col h-[calc(100vh-3.5rem)] overflow-hidden bg-bg">
      {/* Workspace Sub-header */}
      <div className="h-10 px-4 bg-surface border-b border-border flex items-center justify-between shrink-0 text-xs">
        <div className="flex items-center space-x-3">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => navigate('/projects')}
            className="h-7 px-2 text-text-secondary"
            leftIcon={<ArrowLeft className="w-3.5 h-3.5" />}
          >
            Projects
          </Button>
          <span className="text-border">/</span>
          <span className="font-heading font-semibold text-text-primary flex items-center gap-1.5">
            {repoData?.name || projectId}
          </span>
          <Badge variant="accent" size="sm">
            Isolated Copy
          </Badge>
        </div>

        {/* Panel Toggles & Mobile Switcher */}
        <div className="flex items-center space-x-1">
          {/* Mobile switcher */}
          <div className="md:hidden flex items-center bg-bg-secondary p-0.5 rounded-input">
            <button
              onClick={() => setMobileTab('files')}
              className={cn('px-2 py-0.5 rounded text-[11px]', mobileTab === 'files' && 'bg-surface font-semibold')}
            >
              Files
            </button>
            <button
              onClick={() => setMobileTab('editor')}
              className={cn('px-2 py-0.5 rounded text-[11px]', mobileTab === 'editor' && 'bg-surface font-semibold')}
            >
              Editor
            </button>
            <button
              onClick={() => setMobileTab('ai')}
              className={cn('px-2 py-0.5 rounded text-[11px]', mobileTab === 'ai' && 'bg-surface font-semibold')}
            >
              AI
            </button>
          </div>

          <div className="hidden md:flex items-center space-x-1">
            <IconButton
              size="sm"
              variant="ghost"
              aria-label="Toggle explorer panel"
              onClick={() => setLeftOpen(!leftOpen)}
              className={cn('h-7 w-7', !leftOpen && 'text-text-muted')}
            >
              <PanelLeftClose className="w-4 h-4" />
            </IconButton>
            <IconButton
              size="sm"
              variant="ghost"
              aria-label="Toggle assistant panel"
              onClick={() => setRightOpen(!rightOpen)}
              className={cn('h-7 w-7', !rightOpen && 'text-text-muted')}
            >
              <PanelRightClose className="w-4 h-4" />
            </IconButton>
          </div>
        </div>
      </div>

      {/* 3-Panel Main Area */}
      <div className="flex-1 flex overflow-hidden">
        {/* PANEL 1: File Explorer (Left) */}
        <div
          className={cn(
            'w-64 bg-surface border-r border-border flex flex-col shrink-0 transition-all duration-theme',
            !leftOpen && 'hidden md:hidden',
            mobileTab !== 'files' && 'hidden md:flex'
          )}
        >
          <div className="px-3.5 py-2.5 border-b border-border/60 flex items-center justify-between text-xs font-semibold text-text-secondary">
            <span>REPOSITORY EXPLORER</span>
            <span className="font-mono text-[10px] text-text-muted">READ-ONLY</span>
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            {renderFileTree(DEFAULT_WORKSPACE_FILES)}
          </div>
        </div>

        {/* PANEL 2: Center Working Area */}
        <div
          className={cn(
            'flex-1 flex flex-col bg-bg overflow-hidden min-w-0',
            mobileTab !== 'editor' && 'hidden md:flex'
          )}
        >
          {/* Tabs bar */}
          <div className="h-9 bg-surface-elevated border-b border-border flex items-center justify-between px-2 overflow-x-auto shrink-0">
            <div className="flex items-center space-x-1">
              <Tabs
                tabs={centerTabs}
                activeTab={activeCenterTab}
                onChange={setActiveCenterTab}
                variant="underline"
              />
            </div>
          </div>

          {/* Center Content based on Active Tab */}
          <div className="flex-1 overflow-y-auto p-4">
            {activeCenterTab === 'editor' && (
              <div className="h-full flex flex-col rounded-card bg-surface border border-border overflow-hidden shadow-subtle">
                {/* File tab bar */}
                <div className="bg-bg-secondary border-b border-border flex items-center px-2 py-1 space-x-1 overflow-x-auto">
                  {openFiles.map((file) => (
                    <div
                      key={file.path}
                      onClick={() => setSelectedFile(file)}
                      className={cn(
                        'flex items-center space-x-2 px-3 py-1 text-xs rounded-input cursor-pointer transition-colors border',
                        selectedFile?.path === file.path
                          ? 'bg-surface border-border text-accent font-medium shadow-subtle'
                          : 'border-transparent text-text-secondary hover:text-text-primary'
                      )}
                    >
                      <FileCode className="w-3.5 h-3.5 text-text-muted" />
                      <span>{file.name}</span>
                      <button
                        onClick={(e) => closeFile(file.path, e)}
                        className="hover:text-status-error text-text-muted rounded-full p-0.5 ml-1"
                      >
                        ×
                      </button>
                    </div>
                  ))}
                </div>

                {/* Editor Content Area */}
                <div className="flex-1 p-4 overflow-auto font-mono text-xs leading-relaxed text-text-primary bg-surface selection:bg-accent-subtle">
                  <pre className="whitespace-pre">{selectedFile?.content || '// No file selected'}</pre>
                </div>
              </div>
            )}

            {activeCenterTab === 'planning' && (
              <div className="space-y-4 max-w-4xl mx-auto">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-base font-bold text-text-primary">
                      Multi-Agent Execution Plan
                    </h3>
                    <p className="text-xs text-text-secondary mt-0.5">
                      Coordinated by Supervisor Agent and decomposed into Kahn DAG stages.
                    </p>
                  </div>
                  <Badge variant="accent" size="md">
                    PENDING APPROVAL
                  </Badge>
                </div>

                <div className="space-y-3">
                  {[
                    {
                      id: 'TASK-01',
                      title: 'Analyze existing auth schemas and tokens',
                      agent: 'Code Analyst',
                      file: 'app/core/security.py',
                      status: 'COMPLETED',
                    },
                    {
                      id: 'TASK-02',
                      title: 'Implement JWT creation and verification helpers',
                      agent: 'Planning Agent',
                      file: 'app/core/security.py',
                      status: 'READY',
                    },
                    {
                      id: 'TASK-03',
                      title: 'Add JWT bearer dependency route guard',
                      agent: 'Code Generator',
                      file: 'app/api/deps.py',
                      status: 'STAGED',
                    },
                    {
                      id: 'TASK-04',
                      title: 'Security & regression test authoring',
                      agent: 'Risk Analyzer',
                      file: 'tests/test_security.py',
                      status: 'STAGED',
                    },
                  ].map((task) => (
                    <div
                      key={task.id}
                      className="p-3.5 rounded-card bg-surface border border-border flex items-center justify-between"
                    >
                      <div className="space-y-1">
                        <div className="flex items-center space-x-2">
                          <span className="font-mono text-xs font-semibold text-accent">
                            {task.id}
                          </span>
                          <span className="text-xs font-medium text-text-primary">
                            {task.title}
                          </span>
                        </div>
                        <p className="text-[11px] text-text-secondary font-mono">
                          Target: {task.file} • Assigned: {task.agent}
                        </p>
                      </div>
                      <Badge variant={task.status === 'COMPLETED' ? 'success' : 'default'} size="sm">
                        {task.status}
                      </Badge>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {activeCenterTab === 'validation' && (
              <div className="space-y-4 max-w-4xl mx-auto">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-base font-bold text-text-primary">
                      Docker Sandbox & Quality Gate
                    </h3>
                    <p className="text-xs text-text-secondary mt-0.5">
                      Evaluates test runners with non-root execution and zero network access.
                    </p>
                  </div>
                  <Badge variant="success" size="md">
                    GATE: PASSED
                  </Badge>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div className="p-3 rounded-card bg-surface border border-border">
                    <span className="text-[10px] text-text-muted uppercase block">Tests Passed</span>
                    <span className="text-xl font-bold text-status-success font-mono">47</span>
                  </div>
                  <div className="p-3 rounded-card bg-surface border border-border">
                    <span className="text-[10px] text-text-muted uppercase block">Failures / Errors</span>
                    <span className="text-xl font-bold text-text-primary font-mono">0</span>
                  </div>
                  <div className="p-3 rounded-card bg-surface border border-border">
                    <span className="text-[10px] text-text-muted uppercase block">Framework</span>
                    <span className="text-xl font-bold text-accent font-mono">pytest</span>
                  </div>
                </div>

                <div className="p-4 rounded-card bg-surface border border-border space-y-2">
                  <span className="text-xs font-semibold text-text-primary block">
                    Execution Evidence Log
                  </span>
                  <pre className="p-3 rounded bg-bg-secondary font-mono text-[11px] text-text-secondary overflow-x-auto">
                    {`============================= test session starts =============================
platform linux -- Python 3.11.9, pytest-8.3.2
rootdir: /workspace
collected 47 items

tests/test_security.py::test_token_creation PASSED [100%]
============================== 47 passed in 0.42s ==============================
QualityGate Evaluation: PASSED (Zero exit code, full evidence parsed, 0 failures)`}
                  </pre>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* PANEL 3: AI Assistant (Right) */}
        <div
          className={cn(
            'w-80 bg-surface border-l border-border flex flex-col shrink-0 transition-all duration-theme',
            !rightOpen && 'hidden md:hidden',
            mobileTab !== 'ai' && 'hidden md:flex'
          )}
        >
          {/* Header */}
          <div className="p-3 border-b border-border flex items-center justify-between">
            <div className="flex items-center space-x-2">
              <div className="p-1.5 rounded-input bg-accent text-white">
                <Bot className="w-3.5 h-3.5" />
              </div>
              <span className="text-xs font-semibold text-text-primary">
                DevPilot Assistant
              </span>
            </div>
            <Badge variant="accent" size="sm" className="font-mono text-[10px]">
              Context Active
            </Badge>
          </div>

          {/* Conversation history */}
          <div className="flex-1 overflow-y-auto p-3 space-y-3">
            {messages.map((m, idx) => (
              <div
                key={idx}
                className={cn(
                  'flex flex-col space-y-1',
                  m.sender === 'user' ? 'items-end' : 'items-start'
                )}
              >
                <div
                  className={cn(
                    'p-2.5 rounded-card text-xs max-w-[90%] leading-relaxed',
                    m.sender === 'user'
                      ? 'bg-accent text-white shadow-subtle'
                      : 'bg-bg-secondary text-text-primary border border-border/70'
                  )}
                >
                  {m.text}
                </div>
                <span className="text-[10px] text-text-muted px-1">{m.time}</span>
              </div>
            ))}
            {chatMutation.isPending && (
              <div className="flex items-center space-x-1.5 text-xs text-text-muted p-2">
                <div className="w-2 h-2 rounded-full bg-accent animate-ping" />
                <span>Generating plan & response...</span>
              </div>
            )}
          </div>

          {/* Message Input Bar */}
          <div className="p-3 border-t border-border bg-surface-elevated">
            <div className="flex items-center space-x-2">
              <input
                type="text"
                placeholder="Ask about architecture, planning, or code..."
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    handleSendMessage()
                  }
                }}
                className="flex-1 bg-surface text-text-primary text-xs rounded-input border border-border px-3 py-2 focus:outline-none focus:border-accent"
              />
              <IconButton
                size="sm"
                variant="primary"
                aria-label="Send message"
                onClick={handleSendMessage}
                disabled={!chatInput.trim() || chatMutation.isPending}
              >
                <Send className="w-3.5 h-3.5" />
              </IconButton>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
