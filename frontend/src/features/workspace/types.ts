/**
 * DevPilot AI — Workspace Types & Helpers
 */

export interface WorkspaceFile {
  name: string
  path: string
  type: 'file' | 'folder'
  size?: number
  lineCount?: number
  language?: string
  content?: string
  symbols?: string[]
  children?: WorkspaceFile[]
}

/**
 * Maps file extension to Monaco Editor language identifier.
 */
export function getMonacoLanguage(filePath: string): string {
  const ext = filePath.split('.').pop()?.toLowerCase() || ''
  switch (ext) {
    case 'py':
      return 'python'
    case 'js':
    case 'mjs':
    case 'cjs':
      return 'javascript'
    case 'jsx':
      return 'javascript'
    case 'ts':
      return 'typescript'
    case 'tsx':
      return 'typescript'
    case 'json':
      return 'json'
    case 'html':
    case 'htm':
      return 'html'
    case 'css':
    case 'scss':
    case 'sass':
    case 'less':
      return 'css'
    case 'md':
    case 'markdown':
      return 'markdown'
    case 'java':
      return 'java'
    case 'go':
      return 'go'
    case 'rs':
      return 'rust'
    case 'yml':
    case 'yaml':
      return 'yaml'
    case 'xml':
      return 'xml'
    case 'sh':
    case 'bash':
      return 'shell'
    case 'sql':
      return 'sql'
    case 'cpp':
    case 'cc':
    case 'cxx':
    case 'c':
    case 'h':
    case 'hpp':
      return 'cpp'
    case 'cs':
      return 'csharp'
    case 'php':
      return 'php'
    case 'rb':
      return 'ruby'
    default:
      return 'plaintext'
  }
}

/**
 * Converts flat file paths (from backend AST index or important_files)
 * into a structured recursive directory tree.
 */
export function buildFileTree(
  fileItems: Array<{
    file_path: string
    language?: string
    size_bytes?: number
    line_count?: number
    symbols?: string[]
    content?: string
  }>
): WorkspaceFile[] {
  const rootNodes: WorkspaceFile[] = []

  for (const item of fileItems) {
    const parts = item.file_path.split('/').filter(Boolean)
    let currentLevel = rootNodes

    for (let i = 0; i < parts.length; i++) {
      const part = parts[i]
      const isFile = i === parts.length - 1
      const currentPath = parts.slice(0, i + 1).join('/')

      if (isFile) {
        currentLevel.push({
          name: part,
          path: currentPath,
          type: 'file',
          size: item.size_bytes,
          lineCount: item.line_count,
          language: item.language || getMonacoLanguage(part),
          content: item.content,
          symbols: item.symbols,
        })
      } else {
        let existingFolder = currentLevel.find(
          (node) => node.type === 'folder' && node.name === part
        )
        if (!existingFolder) {
          existingFolder = {
            name: part,
            path: currentPath,
            type: 'folder',
            children: [],
          }
          currentLevel.push(existingFolder)
        }
        currentLevel = existingFolder.children!
      }
    }
  }

  // Sort recursively: folders first, then alphabetical files
  const sortTree = (nodes: WorkspaceFile[]) => {
    nodes.sort((a, b) => {
      if (a.type !== b.type) {
        return a.type === 'folder' ? -1 : 1
      }
      return a.name.localeCompare(b.name)
    })
    for (const node of nodes) {
      if (node.children) {
        sortTree(node.children)
      }
    }
  }

  sortTree(rootNodes)
  return rootNodes
}

// Fallback demonstration files for initial exploratory onboarding
export const DEMO_WORKSPACE_FILES: WorkspaceFile[] = [
  {
    name: 'app',
    path: 'app',
    type: 'folder',
    children: [
      {
        name: 'main.py',
        path: 'app/main.py',
        type: 'file',
        language: 'python',
        lineCount: 20,
        size: 512,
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
        path: 'app/core',
        type: 'folder',
        children: [
          {
            name: 'security.py',
            path: 'app/core/security.py',
            type: 'file',
            language: 'python',
            lineCount: 25,
            size: 680,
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

def decode_access_token(token: str):
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
`,
          },
        ],
      },
    ],
  },
  {
    name: 'tests',
    path: 'tests',
    type: 'folder',
    children: [
      {
        name: 'test_security.py',
        path: 'tests/test_security.py',
        type: 'file',
        language: 'python',
        lineCount: 18,
        size: 420,
        content: `"""Pytest Security Test Cases"""
import pytest
from app.core.security import create_access_token, decode_access_token

def test_token_creation():
    token = create_access_token({"sub": "developer@devpilot.ai"})
    assert token is not None
    assert len(token) > 20

def test_token_verification():
    payload = {"sub": "test-user"}
    token = create_access_token(payload)
    decoded = decode_access_token(token)
    assert decoded["sub"] == payload["sub"]
`,
      },
    ],
  },
  {
    name: 'requirements.txt',
    path: 'requirements.txt',
    type: 'file',
    language: 'plaintext',
    lineCount: 4,
    size: 92,
    content: `fastapi==0.110.0
uvicorn==0.28.0
pyjwt==2.8.0
pytest==8.1.1
`,
  },
  {
    name: 'README.md',
    path: 'README.md',
    type: 'file',
    language: 'markdown',
    lineCount: 12,
    size: 280,
    content: `# Auth Microservice

Managed and analyzed by DevPilot AI.
Features automated AST indexing, topological planning, safe patch execution, and Docker sandbox testing.
`,
  },
]
