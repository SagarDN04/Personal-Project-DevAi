import React, { useState, useRef, useEffect } from 'react'
import {
  Send,
  Bot,
  Copy,
  Check,
  Sparkles,
  FileCode,
  Shield,
  Layers,
} from 'lucide-react'
import { IconButton } from '@/components/ui/IconButton'
import { Badge } from '@/components/ui/Badge'
import { useToast } from '@/components/ui/Toast'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '@/services/apiClient'
import { WorkspaceFile } from './types'

interface Message {
  id: string
  sender: 'user' | 'assistant'
  text: string
  timestamp: string
  fileContext?: string
}

interface AIAssistantProps {
  projectId: string
  repoName?: string
  selectedFile: WorkspaceFile | null
  onClose?: () => void
}

export const AIAssistant: React.FC<AIAssistantProps> = ({
  projectId,
  repoName,
  selectedFile,
}) => {
  const { addToast } = useToast()
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const [inputPrompt, setInputPrompt] = useState('')
  const [copiedId, setCopiedId] = useState<string | null>(null)

  const createWelcomeMessage = (): Message => ({
    id: 'welcome-msg',
    sender: 'assistant',
    text: `Hello! I am DevPilot AI, your autonomous software engineering assistant. I am connected to '${repoName || projectId}' and ready to assist with architecture analysis, task decomposition, and sandbox test validation.`,
    timestamp: 'Ready',
  })

  const [messages, setMessages] = useState<Message[]>([createWelcomeMessage()])

  const { data: health } = useQuery({
    queryKey: ['system-health'],
    queryFn: api.getHealth,
  })

  // Reset conversation context when switching repositories
  useEffect(() => {
    setMessages([createWelcomeMessage()])
  }, [projectId, repoName])

  // Scroll to bottom on new messages
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // Real AI Chat Mutation wired to POST /api/ai/chat
  const chatMutation = useMutation({
    mutationFn: (userText: string) => {
      // Incorporate repository and active file context within the prompt string
      // preserving the strict Pydantic ChatRequest(prompt: str) schema without extra fields.
      const contextPrefix = `[Workspace Context: Repository="${repoName || projectId}"${
        selectedFile ? `, ActiveFile="${selectedFile.path}"` : ''
      }]\n\n`

      return api.sendChatMessage({
        prompt: `${contextPrefix}${userText}`,
      })
    },
    onSuccess: (data) => {
      setMessages((prev) => [
        ...prev,
        {
          id: `msg-${Date.now()}`,
          sender: 'assistant',
          text: data.response,
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        },
      ])
    },
    onError: (err: any) => {
      const errorDetail =
        err.response?.data?.detail ||
        err.message ||
        'Could not reach the Groq LLM service. Check backend connection.'

      setMessages((prev) => [
        ...prev,
        {
          id: `msg-err-${Date.now()}`,
          sender: 'assistant',
          text: `[Service Notice]: ${errorDetail}\n\nDevPilot AI is operating in local diagnostic mode. You can still create planning tasks and trigger Docker sandbox validations.`,
          timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        },
      ])
    },
  })

  const handleSend = () => {
    if (!inputPrompt.trim() || chatMutation.isPending) return
    const text = inputPrompt.trim()
    const activeFilePath = selectedFile?.path

    setMessages((prev) => [
      ...prev,
      {
        id: `user-${Date.now()}`,
        sender: 'user',
        text,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        fileContext: activeFilePath,
      },
    ])
    setInputPrompt('')
    chatMutation.mutate(text)
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const handleCopy = (id: string, text: string) => {
    navigator.clipboard.writeText(text)
    setCopiedId(id)
    addToast({
      title: 'Copied',
      message: 'Assistant response copied to clipboard.',
      type: 'info',
    })
    setTimeout(() => setCopiedId(null), 2000)
  }

  const suggestionPrompts = [
    {
      label: 'Analyze Architecture',
      icon: <Layers className="w-3 h-3 text-accent" />,
      prompt: 'Analyze the architecture, dependencies, and entrypoints of this codebase.',
    },
    {
      label: 'Security & Auth Audit',
      icon: <Shield className="w-3 h-3 text-status-warning" />,
      prompt: 'Review potential security vulnerabilities, token mechanisms, and sanitization checks.',
    },
    {
      label: 'Generate Test Plan',
      icon: <Sparkles className="w-3 h-3 text-status-success" />,
      prompt: 'What unit and integration tests should be added to verify edge cases for this project?',
    },
  ]

  return (
    <div className="h-full flex flex-col bg-surface border-l border-border min-w-0 select-none">
      {/* Header */}
      <div className="px-3.5 py-2.5 border-b border-border/80 flex items-center justify-between shrink-0">
        <div className="flex items-center space-x-2 min-w-0">
          <div className="w-6 h-6 rounded-full bg-accent-subtle flex items-center justify-center shrink-0">
            <Bot className="w-3.5 h-3.5 text-accent" />
          </div>
          <div className="min-w-0">
            <h3 className="font-heading text-xs font-bold text-text-primary truncate">
              DevPilot Assistant
            </h3>
            <p className="text-[10px] text-text-muted truncate">
              {selectedFile ? `Focus: ${selectedFile.name}` : 'Context: Whole Workspace'}
            </p>
          </div>
        </div>

        <Badge variant={health?.groq_configured ? 'success' : 'warning'} size="sm">
          {health?.groq_configured ? 'ONLINE' : 'STANDBY'}
        </Badge>
      </div>

      {/* Selected File Context Banner */}
      {selectedFile && (
        <div className="bg-bg-secondary/60 border-b border-border/60 px-3 py-1.5 flex items-center justify-between text-[11px] text-text-secondary shrink-0">
          <div className="flex items-center space-x-1.5 min-w-0">
            <FileCode className="w-3.5 h-3.5 text-accent shrink-0" />
            <span className="font-mono truncate">{selectedFile.path}</span>
          </div>
          <span className="text-[10px] text-text-muted shrink-0">Attached</span>
        </div>
      )}

      {/* Message History */}
      <div className="flex-1 overflow-y-auto p-3 space-y-3 min-h-0">
        {messages.map((msg) => (
          <div
            key={msg.id}
            className={`flex flex-col ${
              msg.sender === 'user' ? 'items-end' : 'items-start'
            } space-y-1`}
          >
            <div className="flex items-center space-x-1.5 px-1 text-[10px] text-text-muted">
              {msg.sender === 'user' ? (
                <>
                  <span>You</span>
                  <span>•</span>
                  <span>{msg.timestamp}</span>
                </>
              ) : (
                <>
                  <Bot className="w-3 h-3 text-accent" />
                  <span className="font-medium text-accent">DevPilot AI</span>
                  <span>•</span>
                  <span>{msg.timestamp}</span>
                </>
              )}
            </div>

            <div
              className={`relative max-w-[90%] rounded-card p-3 text-xs leading-relaxed select-text group ${
                msg.sender === 'user'
                  ? 'bg-accent text-white shadow-subtle'
                  : 'bg-bg-secondary/80 text-text-primary border border-border/80 shadow-subtle'
              }`}
            >
              {msg.fileContext && (
                <div className="text-[10px] opacity-80 font-mono mb-1 pb-1 border-b border-white/20">
                  Ref: {msg.fileContext}
                </div>
              )}

              <div className="whitespace-pre-wrap font-sans">{msg.text}</div>

              {msg.sender === 'assistant' && (
                <div className="absolute top-1.5 right-1.5 opacity-0 group-hover:opacity-100 transition-opacity">
                  <IconButton
                    variant="ghost"
                    size="sm"
                    className="h-6 w-6 text-text-muted hover:text-text-primary bg-surface/80"
                    onClick={() => handleCopy(msg.id, msg.text)}
                    aria-label="Copy assistant response"
                  >
                    {copiedId === msg.id ? (
                      <Check className="w-3 h-3 text-status-success" />
                    ) : (
                      <Copy className="w-3 h-3" />
                    )}
                  </IconButton>
                </div>
              )}
            </div>
          </div>
        ))}

        {chatMutation.isPending && (
          <div className="flex flex-col items-start space-y-1">
            <div className="flex items-center space-x-1.5 px-1 text-[10px] text-accent">
              <Bot className="w-3 h-3 animate-pulse" />
              <span>DevPilot AI is thinking...</span>
            </div>
            <div className="rounded-card p-3 bg-bg-secondary/60 border border-border text-xs flex items-center space-x-1.5 text-text-muted">
              <span className="inline-block w-1.5 h-1.5 rounded-full bg-accent animate-bounce" />
              <span className="inline-block w-1.5 h-1.5 rounded-full bg-accent animate-bounce [animation-delay:0.2s]" />
              <span className="inline-block w-1.5 h-1.5 rounded-full bg-accent animate-bounce [animation-delay:0.4s]" />
            </div>
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Suggestion Chips */}
      <div className="p-2 border-t border-border/60 bg-bg-secondary/30 shrink-0">
        <p className="text-[10px] text-text-muted px-1 mb-1.5 font-medium">Suggestions</p>
        <div className="flex flex-wrap gap-1.5">
          {suggestionPrompts.map((s, idx) => (
            <button
              key={idx}
              onClick={() => {
                setInputPrompt(s.prompt)
              }}
              className="flex items-center space-x-1.5 px-2 py-1 text-[11px] rounded-full bg-surface border border-border/80 text-text-secondary hover:text-text-primary hover:border-accent/60 transition-colors text-left"
            >
              {s.icon}
              <span className="truncate max-w-[160px]">{s.label}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Input Area */}
      <div className="p-3 border-t border-border/80 bg-surface shrink-0 space-y-2">
        <div className="relative">
          <textarea
            value={inputPrompt}
            onChange={(e) => setInputPrompt(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask about architecture, write tasks, or test plans... (Press Enter)"
            rows={2}
            className="w-full resize-none text-xs rounded-input bg-bg-secondary/50 border border-border p-2.5 pr-10 text-text-primary placeholder:text-text-muted focus:outline-none focus:ring-1 focus:ring-accent focus:border-accent"
          />
          <div className="absolute right-2 bottom-2.5">
            <IconButton
              variant="primary"
              size="sm"
              disabled={!inputPrompt.trim() || chatMutation.isPending}
              onClick={handleSend}
              aria-label="Send message"
              className="h-7 w-7"
            >
              <Send className="w-3.5 h-3.5" />
            </IconButton>
          </div>
        </div>

        <div className="flex items-center justify-between text-[10px] text-text-muted px-0.5">
          <span>Shift+Enter for newline</span>
          <span className="font-mono">FastAPI Groq Client</span>
        </div>
      </div>
    </div>
  )
}
