import React, { useRef } from 'react'
import Editor, { Monaco } from '@monaco-editor/react'
import { FileCode, Lock, Code2, AlertCircle } from 'lucide-react'
import { Badge } from '@/components/ui/Badge'
import { EmptyState } from '@/components/ui/EmptyState'
import { useTheme } from '@/hooks/useTheme'
import { WorkspaceFile, getMonacoLanguage } from './types'

interface CodeEditorProps {
  file: WorkspaceFile | null
  onClose?: () => void
}

export const CodeEditor: React.FC<CodeEditorProps> = ({ file }) => {
  const { resolvedTheme } = useTheme()
  const editorRef = useRef<any>(null)

  const handleEditorWillMount = (monaco: Monaco) => {
    // DevPilot AI Custom Dark Theme matching Soft Charcoal (#242522)
    monaco.editor.defineTheme('devpilot-dark', {
      base: 'vs-dark',
      inherit: true,
      rules: [
        { token: 'comment', foreground: '77746D', fontStyle: 'italic' },
        { token: 'keyword', foreground: 'D18A70', fontStyle: 'bold' },
        { token: 'string', foreground: '7E9F84' },
        { token: 'number', foreground: 'D4A269' },
        { token: 'type', foreground: '8E9BA4' },
      ],
      colors: {
        'editor.background': '#242522',
        'editor.foreground': '#F1EDE6',
        'editor.lineHighlightBackground': '#2D2E2A',
        'editorLineNumber.foreground': '#77746D',
        'editorLineNumber.activeForeground': '#D18A70',
        'editor.selectionBackground': '#42342E',
        'editorCursor.foreground': '#D18A70',
        'editorIndentGuide.background': '#3B3B35',
        'editorIndentGuide.activeBackground': '#77746D',
      },
    })

    // DevPilot AI Custom Light Theme matching Warm Oatmeal (#F7F5F1)
    monaco.editor.defineTheme('devpilot-light', {
      base: 'vs',
      inherit: true,
      rules: [
        { token: 'comment', foreground: '969087', fontStyle: 'italic' },
        { token: 'keyword', foreground: 'B96F55', fontStyle: 'bold' },
        { token: 'string', foreground: '66866C' },
        { token: 'number', foreground: 'C18A4D' },
        { token: 'type', foreground: '74818A' },
      ],
      colors: {
        'editor.background': '#FFFFFF',
        'editor.foreground': '#292A26',
        'editor.lineHighlightBackground': '#FAF8F5',
        'editorLineNumber.foreground': '#969087',
        'editorLineNumber.activeForeground': '#B96F55',
        'editor.selectionBackground': '#F3E5DE',
        'editorCursor.foreground': '#B96F55',
        'editorIndentGuide.background': '#E6E1D9',
        'editorIndentGuide.activeBackground': '#B96F55',
      },
    })
  }

  const handleEditorDidMount = (editor: any) => {
    editorRef.current = editor
  }

  if (!file) {
    return (
      <div className="h-full flex items-center justify-center p-8 bg-surface rounded-card border border-border">
        <EmptyState
          icon={<Code2 className="w-10 h-10 text-accent" />}
          title="No File Selected"
          description="Select a file from the repository explorer on the left to inspect its syntax, AST symbols, and structure."
        />
      </div>
    )
  }

  const monacoLanguage = file.language || getMonacoLanguage(file.name)
  const isDemoOrHasContent = typeof file.content === 'string'

  // If the file content is known (sample fixture), show it directly
  // Otherwise, if this is a real uploaded repository whose raw text endpoint is not yet exposed by the backend,
  // display the structured AST intelligence data honestly without fabricating fake code.
  const displayContent = isDemoOrHasContent
    ? file.content!
    : `/**
 * ============================================================================
 * DevPilot AI — AST Code Intelligence File Summary
 * ============================================================================
 * Target File: ${file.path}
 * Detected Language: ${monacoLanguage}
 * File Size: ${file.size ? `${file.size} bytes` : 'Indexed'}
 * Total Lines: ${file.lineCount || 'N/A'}
 *
 * Notice:
 * The backend Repository Service has parsed and indexed this file's AST tree.
 * Direct raw source streaming (GET /api/repository/{id}/file) is a planned
 * Day 9 backend capability. Safe code modifications are executed strictly
 * through validated AI patches in the Execution engine.
 * ============================================================================
 */

${file.symbols && file.symbols.length > 0 ? `// Extracted Symbols (${file.symbols.length}):\n${file.symbols.map((s) => `// • ${s}`).join('\n')}\n\n` : ''}// Ready for Planning Council analysis and Sandbox Validation.
`

  return (
    <div className="h-full flex flex-col rounded-card bg-surface border border-border overflow-hidden shadow-subtle">
      {/* Editor File Header */}
      <div className="h-10 bg-bg-secondary/70 border-b border-border/80 px-4 flex items-center justify-between shrink-0">
        <div className="flex items-center space-x-2.5 min-w-0">
          <FileCode className="w-4 h-4 text-accent shrink-0" />
          <span className="font-mono text-xs font-semibold text-text-primary truncate">
            {file.path}
          </span>
          <Badge variant="default" size="sm">
            {monacoLanguage}
          </Badge>
          {file.lineCount && (
            <span className="text-[11px] text-text-muted font-mono hidden sm:inline">
              {file.lineCount} lines
            </span>
          )}
        </div>

        <div className="flex items-center space-x-2 shrink-0">
          <div className="flex items-center space-x-1 text-[11px] text-text-secondary bg-surface px-2 py-0.5 rounded border border-border/60">
            <Lock className="w-3 h-3 text-text-muted" />
            <span className="font-mono text-[10px]">READ-ONLY</span>
          </div>
        </div>
      </div>

      {/* Security & Verification Notice */}
      {!isDemoOrHasContent && (
        <div className="bg-bg-secondary/40 border-b border-border/60 px-4 py-1.5 flex items-center space-x-2 text-xs text-text-secondary shrink-0">
          <AlertCircle className="w-3.5 h-3.5 text-status-info shrink-0" />
          <span className="text-[11px]">
            Viewing AST-indexed file metadata. Safe automated patches can be generated in the Planning tab.
          </span>
        </div>
      )}

      {/* Monaco Editor Container */}
      <div className="flex-1 w-full min-h-0 relative">
        <Editor
          height="100%"
          language={monacoLanguage}
          value={displayContent}
          theme={resolvedTheme === 'dark' ? 'devpilot-dark' : 'devpilot-light'}
          beforeMount={handleEditorWillMount}
          onMount={handleEditorDidMount}
          options={{
            readOnly: true,
            domReadOnly: true,
            fontSize: 13,
            fontFamily: "'JetBrains Mono', 'Fira Code', 'Cascadia Code', monospace",
            lineNumbers: 'on',
            lineNumbersMinChars: 3,
            lineDecorationsWidth: 8,
            glyphMargin: false,
            folding: true,
            minimap: { enabled: false },
            scrollBeyondLastLine: false,
            wordWrap: 'on',
            renderLineHighlight: 'all',
            smoothScrolling: true,
            cursorBlinking: 'smooth',
            overviewRulerBorder: false,
            scrollbar: {
              verticalScrollbarSize: 8,
              horizontalScrollbarSize: 8,
            },
          }}
        />
      </div>
    </div>
  )
}
