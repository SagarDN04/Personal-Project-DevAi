# DevPilot AI – Autonomous AI Software Engineer

[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Groq](https://img.shields.io/badge/Groq-API-F55036.svg)](https://groq.com)
[![Pydantic](https://img.shields.io/badge/Pydantic-v2-E92063.svg?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)

DevPilot AI is an advanced, autonomous AI software engineering platform engineered to assist and automate full-lifecycle software development. Through a multi-agent architectural pipeline, DevPilot AI reads codebases, plans development tasks, generates code, debugs errors, runs automated tests, conducts code reviews, and coordinates with version control systems (e.g. GitHub).

This repository contains the backend service and foundational architecture for **Day 1: Backend Setup & Groq API Integration**.

---

## Table of Contents

1. [Project Overview & Architecture](#1-project-overview--architecture)
2. [Technology Stack](#2-technology-stack)
3. [Project Directory Structure](#3-project-directory-structure)
4. [Prerequisites](#4-prerequisites)
5. [Windows Setup & Installation](#5-windows-setup--installation)
   - [A. Clone / Open Project](#a-clone--open-project)
   - [B. Virtual Environment Setup](#b-virtual-environment-setup)
   - [C. Dependency Installation](#c-dependency-installation)
6. [Groq API Key Configuration](#6-groq-api-key-configuration)
7. [Starting the FastAPI Backend](#7-starting-the-fastapi-backend)
8. [API Documentation & Endpoints](#8-api-documentation--endpoints)
9. [Testing Through Swagger UI](#9-testing-through-swagger-ui)
10. [Automated Test Suite](#10-automated-test-suite)
11. [Common Errors & Troubleshooting](#11-common-errors--troubleshooting)
12. [Future Milestones Roadmap](#12-future-milestones-roadmap)

---

## 1. Project Overview & Architecture

DevPilot AI is structured to support specialized multi-agent workflows (powered by LangGraph in upcoming stages):

1. **Supervisor Agent**: Orchestrates agent communication and task dispatching.
2. **Repository Analysis Agent**: Parses dependency graphs, abstract syntax trees (AST), and project context.
3. **Planning Agent**: Translates user requirements into atomic, verifiable implementation steps.
4. **Developer Agent**: Writes high-quality, typed, production-ready code.
5. **Debugging Agent**: Analyzes stack traces, reproduces errors, and isolates root causes.
6. **Testing Agent**: Authors unit and integration tests and evaluates test suites.
7. **Code Review Agent**: Validates security, maintainability, and coding standards.

### Day 1 Scope

Day 1 establishes the production backend foundation:
- Modular FastAPI server with robust dependency injection.
- Reusable LLM service integrating the official Groq Python SDK.
- Strict Pydantic v2 validation for inputs and responses.
- Resilient error handling preventing server crashes on external API failures.
- Zero credential leakage via Git isolation and logging masks.

---

## 2. Technology Stack

- **Programming Language**: Python 3.11+
- **Backend Web Framework**: FastAPI
- **ASGI Server**: Uvicorn
- **AI Inference Provider**: Groq API
- **AI SDK**: Official Groq Python SDK (`groq`)
- **Active LLM Model**: `openai/gpt-oss-120b` (supported by Groq)
- **Data Validation & Settings**: Pydantic v2 & `pydantic-settings`
- **Environment Management**: `python-dotenv`
- **Testing Framework**: `pytest`, `pytest-asyncio`, `httpx` (FastAPI TestClient)
- **Interactive Documentation**: Swagger UI (OpenAPI 3.1)
- **Version Control**: Git

---

## 3. Project Directory Structure

```text
DevPilot-AI/
│
├── backend/
│   ├── app/
│   │   ├── __init__.py           # Backend package initialization
│   │   ├── main.py               # FastAPI entrypoint, lifespan, CORS, health endpoints
│   │   │
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   └── routes/
│   │   │       ├── __init__.py
│   │   │       ├── ai_routes.py                 # AI endpoints: POST /api/ai/chat
│   │   │       ├── repository_routes.py         # Ingestion endpoints: POST /api/repository/upload
│   │   │       └── code_intelligence_routes.py  # Code Intelligence: /index, /symbols, /dependencies
│   │   │
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   ├── llm_service.py                   # Reusable Groq LLM service & custom exception mapping
│   │   │   ├── repository_service.py            # Safe ZIP extraction, scanner, and Groq summarizer
│   │   │   ├── ast_parser.py                    # Static Python AST analysis, functions, classes, imports
│   │   │   ├── symbol_resolver.py               # Repository symbol catalog & internal/external resolution
│   │   │   ├── dependency_analyzer.py           # Directed dependency graphs & circular cycle detection
│   │   │   └── code_indexer.py                  # Incremental hash-based indexing orchestration
│   │   │
│   │   ├── schemas/
│   │   │   ├── __init__.py
│   │   │   ├── ai_schema.py                     # Chat and Health Pydantic schemas
│   │   │   ├── repository_schema.py             # Repository analysis & structural schemas
│   │   │   └── code_intelligence_schema.py      # Codebase index, symbol, and dependency schemas
│   │   │
│   │   └── core/
│   │       ├── __init__.py
│   │       └── config.py                        # App settings, workspace paths, API key masking
│   │
│   ├── tests/
│   │   ├── __init__.py
│   │   ├── conftest.py                          # Pytest fixtures and mock client configurations
│   │   ├── test_health.py                       # Tests for /, /health, /docs, /openapi.json (4 tests)
│   │   ├── test_ai_routes.py                    # Tests for /api/ai/chat (validation, errors, CORS) (10 tests)
│   │   ├── test_llm_service.py                  # Unit tests for LLMService and credential safety (6 tests)
│   │   ├── test_live_groq.py                    # Live Groq API integration test (2 tests)
│   │   ├── test_repository_routes.py            # Tests for ZIP upload, Zip Slip defense, and scanner (8 tests)
│   │   └── test_code_intelligence.py            # Day 3 AST parser, symbols, dependencies, and index tests (17 tests)
│   │
│   ├── .env                      # Local secret environment variables (Git-ignored)
│   ├── .env.example              # Sanitized environment template for reference
│   ├── .gitignore                # Backend-specific ignore rules
│   └── requirements.txt          # Python dependencies
│
├── frontend/                     # Placeholder for React/Vite dashboard
│   └── README.md
├── workspace/                    # Placeholder for sandboxed codebases & repository clones
│   └── README.md
├── README.md                     # Comprehensive project documentation
└── .gitignore                    # Root repository ignore rules
```

---

## 4. Prerequisites

Before running DevPilot AI, ensure the following are installed on your Windows machine:

1. **Python 3.11 or higher**
   - Download from [python.org](https://www.python.org/downloads/)
   - Check "Add python.exe to PATH" during installation.
2. **Git for Windows**
   - Download from [git-scm.com](https://git-scm.com/download/win)
3. **PowerShell 5.1+ or PowerShell 7+** (built into Windows 10/11)
4. **Groq API Key**
   - Obtain a key from the [Groq Console](https://console.groq.com/keys)

---

## 5. Windows Setup & Installation

All steps below use standard Windows PowerShell commands.

### A. Clone / Open Project

Open PowerShell and navigate to the project directory:

```powershell
# Navigate to the DevPilot-AI project directory
cd "C:\Sagar\Personal Project\DevPilot-AI"
```

### B. Virtual Environment Setup

Create and activate a virtual environment inside the `backend` folder:

```powershell
# Navigate into backend
cd backend

# Create virtual environment named 'venv'
python -m venv venv

# If PowerShell blocks script execution, temporarily allow local scripts:
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process

# Activate the virtual environment
.\venv\Scripts\Activate.ps1
```

*(You will see `(venv)` prepended to your PowerShell prompt upon successful activation).*

### C. Dependency Installation

Install all required packages from `requirements.txt`:

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

---

## 6. Groq API Key Configuration

1. In the `backend` folder, verify that a `.env` file exists. If starting fresh, copy `.env.example`:

```powershell
# In C:\Sagar\Personal Project\DevPilot-AI\backend
Copy-Item .env.example .env
```

2. Open `backend\.env` in your text editor (VS Code, Notepad, etc.) and configure your Groq API credentials:

```env
# Groq AI Provider Configuration
GROQ_API_KEY=your_actual_groq_api_key_here
GROQ_MODEL=openai/gpt-oss-120b

# Server Configuration
HOST=127.0.0.1
PORT=8000
ENVIRONMENT=development
LOG_LEVEL=INFO

# CORS Configuration (comma-separated origins)
ALLOWED_ORIGINS=http://localhost:3000,http://localhost:5173,http://127.0.0.1:3000,http://127.0.0.1:5173
```

> **Security Notice**:
> - Never hardcode API keys in Python source files.
> - Never commit `.env` to Git. It is excluded by `.gitignore`.
> - The backend never exposes the API key in client responses or Swagger documentation.

---

## 7. Starting the FastAPI Backend

Run the server with Uvicorn from the `backend` directory:

```powershell
# Ensure you are in DevPilot-AI\backend and venv is active
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Output:
```text
INFO:     Will watch for changes in: ['C:\\Sagar\\Personal Project\\DevPilot-AI\\backend']
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
INFO:     Started reloader process
INFO:     Started server process
INFO:     Initializing DevPilot AI v0.1.0...
INFO:     Environment: development
INFO:     Groq Model: openai/gpt-oss-120b
INFO:     Groq API configured: True
INFO:     Application startup complete.
```

The server is now live at `http://127.0.0.1:8000`.

---

## 8. API Documentation & Endpoints

| Method | Endpoint | Description | Response Codes |
|---|---|---|---|
| `GET` | `/` | Welcome message & application status | `200 OK` |
| `GET` | `/health` | Health-check endpoint & Groq status | `200 OK` |
| `GET` | `/docs` | Interactive Swagger UI documentation | `200 OK` |
| `GET` | `/redoc` | Interactive ReDoc documentation | `200 OK` |
| `POST` | `/api/ai/chat` | AI completion using Groq LLM | `200`, `401`, `422`, `429`, `502`, `503` |
| `POST` | `/api/repository/upload` | Upload ZIP, extract safely, scan languages/frameworks, and summarize | `201`, `400`, `500` |
| `GET` | `/api/repository/{id}` | Query cached repository structural analysis | `200`, `404`, `500` |
| `POST` | `/api/repository/{id}/index` | Generate file-level AST index, symbols, and dependency graph | `200`, `404`, `500` |
| `GET` | `/api/repository/{id}/index` | Retrieve codebase index for a repository | `200`, `404`, `500` |
| `GET` | `/api/repository/{id}/symbols` | Retrieve all extracted functions, classes, and methods | `200`, `404`, `500` |
| `GET` | `/api/repository/{id}/dependencies` | Retrieve directed dependency graph & circular dependency cycles | `200`, `404`, `500` |

### Detailed Endpoint Specifications

#### 1. GET `/`
- **Description**: Returns basic application metadata and links.
- **Example Response**:
  ```json
  {
    "message": "Welcome to DevPilot AI - Autonomous AI Software Engineer API",
    "status": "online",
    "version": "0.1.0",
    "docs_url": "/docs"
  }
  ```

#### 2. GET `/health`
- **Description**: Health monitor reporting service readiness and Groq configuration status.
- **Example Response**:
  ```json
  {
    "status": "healthy",
    "app": "DevPilot AI",
    "version": "0.1.0",
    "groq_configured": true,
    "groq_model": "openai/gpt-oss-120b"
  }
  ```

#### 3. POST `/api/ai/chat`
- **Description**: Submits a prompt to Groq and returns the generated AI completion.
- **Request Headers**: `Content-Type: application/json`
- **Request Body**:
  ```json
  {
    "prompt": "Explain what DevPilot AI is."
  }
  ```
- **Success Response (`200 OK`)**:
  ```json
  {
    "response": "DevPilot AI is an AI-powered autonomous software engineering platform...",
    "model": "openai/gpt-oss-120b"
  }
  ```
- **Validation Failure (`422 Unprocessable Entity`)**:
  When sending an empty or whitespace string `""` or `"   "`:
  ```json
  {
    "detail": [
      {
        "type": "value_error",
        "loc": ["body", "prompt"],
        "msg": "Value error, Prompt cannot be empty or contain only whitespace.",
        "input": ""
      }
    ]
  }
  ```
- **Configuration Error (`503 Service Unavailable`)**:
  When `GROQ_API_KEY` is not set:
  ```json
  {
    "detail": "Groq API key is not configured. Please set a valid GROQ_API_KEY in backend/.env"
  }
  ```

#### 4. POST `/api/repository/upload`
- **Description**: Ingests an existing software codebase as a ZIP archive, extracts it into an isolated workspace directory, guards against Zip Slip and Zip Bombs, scans code files for programming languages and frameworks, and generates a structured AI overview via Groq.
- **Request Type**: `multipart/form-data`
- **Form Field**: `file`: ZIP archive file (max 50 MB)
- **Success Response (`201 Created`)**:
  ```json
  {
    "repository_id": "37f1f7b7-253f-496d-ad4f-8ceb1b0bb34b",
    "repository_name": "my-project",
    "languages": ["TypeScript", "HTML", "CSS"],
    "frameworks": ["React", "Vite"],
    "important_files": [
      "package.json",
      "README.md",
      "index.html",
      "src/App.tsx",
      "src/main.tsx"
    ],
    "file_count": 6,
    "directory_count": 1,
    "file_tree": "my-project/\n  ├── index.html\n  ├── package.json\n  └── src/\n      ├── App.tsx\n      └── main.tsx",
    "summary": "DevPilot AI identified a React single-page frontend application created with Vite...",
    "project_overview": {
      "purpose": "Software engineering repository built with TypeScript, HTML, CSS.",
      "technologies": ["React", "Vite", "TypeScript", "HTML", "CSS"],
      "important_modules": ["package.json", "src/App.tsx", "src/main.tsx"],
      "ai_generated": true
    },
    "status": "analysis_completed"
  }
  ```
- **Security / Validation Rejections (`400 Bad Request`)**:
  - Non-ZIP file provided (`Only .zip archives are permitted`).
  - Path traversal attempt detected (`Malicious archive entry detected attempting path traversal`).
  - Uncompressed size exceeds limit (`Uncompressed archive exceeds safety extraction limit`).
  - Corrupt archive or empty archive.

#### 5. GET `/api/repository/{repository_id}`
- **Description**: Returns stored analysis metadata and structural file tree for a previously analyzed repository.
- **Success Response (`200 OK`)**: Same schema as `/api/repository/upload`.
- **Not Found (`404 Not Found`)**: If repository ID has not been analyzed or does not exist.

#### 6. POST `/api/repository/{repository_id}/index`
- **Description**: Initiates static AST parsing, symbol extraction, and dependency graph construction across all repository source files. Implements incremental change detection using file SHA-256 hashes.
- **Success Response (`200 OK`)**:
  ```json
  {
    "repository_id": "f0808150-ebd1-40be-b6a8-aa10f1ba2c18",
    "repository_name": "my-service",
    "total_files_indexed": 5,
    "total_lines_of_code": 38,
    "indexed_languages": ["Python"],
    "total_functions": 3,
    "total_classes": 2,
    "total_methods": 2,
    "files": [
      {
        "file_path": "app/main.py",
        "language": "Python",
        "size_bytes": 142,
        "line_count": 6,
        "file_hash": "a1b2c3...",
        "functions": [{"name": "create_app", "parameters": [], "start_line": 4, "end_line": 5}],
        "classes": [],
        "imports": [{"source": "app.api.routes", "imported_names": ["router"], "line_number": 2}],
        "symbols": ["create_app"],
        "parsing_status": "success"
      }
    ],
    "summary": "Indexed 5 files containing 3 functions and 2 classes.",
    "created_at": "2026-11-10T13:03:22.687Z"
  }
  ```

#### 7. GET `/api/repository/{repository_id}/index`
- **Description**: Retrieves the cached codebase index for an indexed repository.
- **Success Response (`200 OK`)**: Same schema as `/api/repository/{id}/index`.

#### 8. GET `/api/repository/{repository_id}/symbols`
- **Description**: Returns a consolidated catalog of all classes, functions, and methods across the codebase.
- **Success Response (`200 OK`)**:
  ```json
  {
    "repository_id": "f0808150-ebd1-40be-b6a8-aa10f1ba2c18",
    "total_symbols": 7,
    "total_functions": 3,
    "total_classes": 2,
    "total_methods": 2,
    "symbols": [
      {
        "name": "Router",
        "kind": "class",
        "file_path": "app/api/routes.py",
        "line_number": 3,
        "end_line": 6,
        "signature": "class Router"
      },
      {
        "name": "route",
        "kind": "method",
        "file_path": "app/api/routes.py",
        "line_number": 4,
        "end_line": 5,
        "signature": "def route(path: str)",
        "parent": "Router"
      }
    ]
  }
  ```

#### 9. GET `/api/repository/{repository_id}/dependencies`
- **Description**: Returns the internal directed dependency graph, external third-party/stdlib package list, and detected circular dependency cycles.
- **Success Response (`200 OK`)**:
  ```json
  {
    "repository_id": "f0808150-ebd1-40be-b6a8-aa10f1ba2c18",
    "nodes": ["app/api/routes.py", "app/main.py", "app/services/worker.py", "app/utils/helpers.py"],
    "edges": [
      {
        "source": "app/main.py",
        "target": "app/api/routes.py",
        "imported_module": "app.api.routes",
        "symbol": "router"
      }
    ],
    "adjacency_list": {
      "app/main.py": ["app/api/routes.py", "app/services/worker.py"],
      "app/api/routes.py": ["app/services/worker.py"],
      "app/services/worker.py": ["app/utils/helpers.py"]
    },
    "internal_dependencies_count": 4,
    "external_dependencies": ["os"],
    "circular_dependencies": []
  }
  ```

#### 10. POST `/api/planning/{repository_id}/plan` (Day 4)
- **Description**: Decomposes a user software request into an atomic, dependency-ordered, topologically staged execution plan with risk assessment (`PENDING_APPROVAL`).
- **Request Body**:
  ```json
  {
    "request": "Add JWT authentication to my FastAPI service",
    "constraints": ["Use PyJWT", "Preserve existing user models"]
  }
  ```

#### 11. POST `/api/planning/{repository_id}/plan/{plan_id}/approve` (Day 4)
- **Description**: Explicitly records user approval for an execution plan. Sets `approval_status = "APPROVED"`. Invariant: Zero repository files are touched in Day 4.

#### 12. POST `/api/execution/{repository_id}/plan/{plan_id}/execute` (Day 5)
- **Description**: Triggers code generation and safe patch execution on an isolated working copy of the repository.
- **Request Body**:
  ```json
  {
    "confirm_execution": true,
    "execution_notes": "Proceed with JWT authentication implementation"
  }
  ```
- **Success Response (`202 Accepted`)**: Returns per-task execution results, created/modified/deleted files, and overall status (`COMPLETED`, `PARTIALLY_COMPLETED`, or `FAILED`).

#### 13. GET `/api/execution/{repository_id}/{execution_id}` (Day 5)
- **Description**: Retrieves current execution lifecycle status, task counts, changed files summary, and rollback availability.

#### 14. POST `/api/execution/{repository_id}/{execution_id}/rollback` (Day 5)
- **Description**: Restores modified/deleted files from pre-execution snapshots and removes created files. Enforces idempotent guard against double-rollback.

---

## 9. Testing Through Swagger UI

1. Open your web browser and navigate to:
   [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
2. Locate the **AI Endpoints** section.
3. Click on **`POST /api/ai/chat`**.
4. Click the **"Try it out"** button in the top right of the route box.
5. In the request body editor, enter:
   ```json
   {
     "prompt": "Write a Python function to check if a number is prime with docstring."
   }
   ```
6. Click **"Execute"**.
7. Scroll down to inspect the **Response body** (`200 OK`) and verify the Groq-generated Python code.
8. Test invalid validation: Enter `{"prompt": "   "}` and click **"Execute"** to observe HTTP `422 Unprocessable Entity`.

---

## 10. Automated Test Suite

DevPilot AI includes comprehensive unit and integration tests covering API routing, schema validation, Groq exception handling, security masking, and live inference.

### Run All Tests

In PowerShell, from the project root:

```powershell
# Run the test suite
python -m pytest "DevPilot-AI/backend/tests" -v
```

### Test Suite Breakdown

- `test_health.py`:
  - `test_root_endpoint`: Verifies `/` returns 200 with online status.
  - `test_health_endpoint`: Verifies `/health` reports healthy and Groq status.
  - `test_swagger_ui_endpoint`: Verifies `/docs` serves Swagger UI assets.
  - `test_openapi_json`: Verifies `/openapi.json` exports OpenAPI schema.
- `test_ai_routes.py`:
  - `test_chat_success`: Verifies valid chat prompt generates 200 OK response.
  - `test_chat_empty_prompt_rejected`: Verifies empty prompt returns 422.
  - `test_chat_whitespace_prompt_rejected`: Verifies whitespace prompt returns 422.
  - `test_chat_missing_prompt_field`: Verifies omitted prompt field returns 422.
  - `test_chat_missing_api_key_error`: Verifies missing key returns 503 without crash.
  - `test_chat_invalid_api_credentials_error`: Verifies invalid key returns 401 cleanly.
  - `test_chat_rate_limit_error`: Verifies Groq rate limit returns 429.
  - `test_chat_connection_error`: Verifies network failure returns 503.
  - `test_chat_api_failure_does_not_crash_app`: Verifies app survives failures.
  - `test_cors_preflight`: Verifies CORS headers on preflight OPTIONS.
- `test_llm_service.py`:
  - `test_settings_masked_key`: Asserts raw keys are never leaked in string representation.
  - `test_llm_service_missing_key_raises_config_error`: Verifies LLMConfigError is raised.
  - `test_llm_service_generate_response_success`: Verifies correct Groq invocation.
  - `test_llm_service_maps_authentication_error`: Verifies error translation.
  - `test_llm_service_maps_rate_limit_error`: Verifies rate limit mapping.
  - `test_llm_service_maps_connection_error`: Verifies network mapping.
- `test_live_groq.py`:
  - `test_live_groq_client_completion`: Verifies live Groq API inference.
  - `test_live_chat_endpoint`: Verifies live end-to-end `POST /api/ai/chat`.
- `test_repository_routes.py`:
  - `test_upload_react_repository_success`: Tests React + Vite upload and scanner.
  - `test_upload_python_fastapi_repository`: Tests Python + FastAPI upload and scanner.
  - `test_upload_non_zip_rejected`: Validates non-zip files return 400.
  - `test_upload_corrupt_zip_rejected`: Validates corrupt archives return 400.
  - `test_upload_empty_zip_rejected`: Validates empty archives return 400.
  - `test_zip_slip_path_traversal_defense`: Validates Zip Slip exploits are blocked.
  - `test_exclude_unnecessary_folders`: Ensures node_modules and .git are ignored.
  - `test_get_existing_repository_analysis`: Tests cached repository analysis lookup.
- `test_code_intelligence.py`:
  - `test_python_function_extraction`: Verifies parameters, docstrings, and return types.
  - `test_python_class_extraction`: Verifies base classes, docstrings, and class bodies.
  - `test_method_extraction`: Verifies methods inside classes with scope tracking.
  - `test_import_extraction`: Verifies absolute, aliased, from-imports, and relative dot levels.
  - `test_nested_function_extraction`: Verifies functions nested inside other functions.
  - `test_syntax_error_handling`: Verifies files with broken syntax return `syntax_error` without crashing.
  - `test_empty_source_file_handling`: Verifies blank/comment files return `empty`.
  - `test_internal_dependency_resolution`: Verifies mapping internal imports to project files.
  - `test_external_dependency_detection`: Verifies classifying third-party and standard library modules.
  - `test_circular_dependency_detection`: Verifies cycle detection algorithm on `a.py -> b.py -> a.py`.
  - `test_file_level_indexing`: Verifies end-to-end codebase indexing with hashes and line counts.
  - `test_exclusion_of_unnecessary_directories`: Verifies node_modules, .git, venv are ignored.
  - `test_secret_and_binary_file_exclusion`: Verifies .env, keys, and binary files are skipped.
  - `test_invalid_repository_id`: Verifies 404 response for unknown repository IDs.
  - `test_successful_index_retrieval`: Verifies POST and GET `/api/repository/{id}/index`.
  - `test_symbol_api`: Verifies GET `/api/repository/{id}/symbols`.
  - `test_dependency_api`: Verifies GET `/api/repository/{id}/dependencies`.
- `test_planning_agents.py`:
  - `test_supervisor_request_validation`: Verifies input length limits and rejection of empty prompts.
  - `test_request_classification`: Tests categorization (AUTHENTICATION, BUG_FIX, DATABASE, etc.).
  - `test_repository_context_retrieval`: Verifies loading indexed codebase stats and symbols into context.
  - `test_code_analyst_relevant_file_extraction`: Asserts relevant files and symbols are extracted from AST index.
  - `test_planning_agent_task_generation`: Verifies atomic task decomposition with validation criteria.
  - `test_task_dependency_validation`: Confirms non-existent prerequisites and circular dependencies raise errors.
  - `test_task_router_assignment`: Verifies agent capability matching and Kahn's topological staging.
  - `test_risk_analyzer_severity_classification`: Tests dependency centrality analysis and security risk scoring.
  - `test_structured_execution_plan_generation`: Tests end-to-end multi-agent plan creation.
  - `test_invalid_repository_handling`: Verifies 404 response for missing repository.
  - `test_missing_code_index_handling`: Verifies automatic on-demand index creation.
  - `test_groq_api_failure_handling`: Verifies graceful fallback to deterministic planning heuristics.
  - `test_plan_retrieval`: Tests `GET /api/planning/{repo_id}/plan/{plan_id}`.
  - `test_plan_approval`: Tests `POST /api/planning/{repo_id}/plan/{plan_id}/approve`.
  - `test_approval_does_not_execute_code_modifications`: Invariant test ensuring workspace files remain 100% untouched.
- `test_code_execution.py` (Day 5):
  - `test_code_generation_with_mock_llm`: Verifies CodeGenerationAgent produces structured CodeChange list.
  - `test_malformed_llm_output_returns_empty`: Verifies malformed JSON produces a safe fallback rather than crashing.
  - `test_groq_service_failure_returns_empty`: Verifies API failures are handled gracefully.
  - `test_valid_unified_diff_validation`: Verifies PatchValidator accepts valid unified diffs against existing files.
  - `test_empty_unified_diff_rejected`: Verifies MODIFY change with empty diff is rejected.
  - `test_path_traversal_rejected`: Blocks `../../` path traversal exploits.
  - `test_absolute_path_rejected`: Blocks absolute paths (`/etc/passwd`, `C:\...`).
  - `test_symlink_escape_detection`: Detects symlinks escaping the workspace boundary.
  - `test_env_file_modification_rejected`: Blocks modification of `.env`, `.env.*`, and credential files.
  - `test_unauthorized_execution_rejected`: Rejects execution requests with `confirm_execution=False`.
  - `test_unapproved_plan_rejected`: Rejects plans in `PENDING_APPROVAL` status.
  - `test_create_operation`: Verifies CREATE operation creates files in the isolated workspace.
  - `test_modify_operation`: Verifies MODIFY operation applies unified diffs.
  - `test_delete_operation`: Verifies DELETE operation removes target files with rollback backup.
  - `test_rollback_modified_files`: Restores modified files to their original pre-execution byte content.
  - `test_rollback_created_files`: Removes created files during rollback.
  - `test_rollback_deleted_files`: Re-creates deleted files from pre-execution snapshots.
  - `test_partial_execution_failure`: Handles mixed outcomes reporting PARTIALLY_COMPLETED or FAILED.
  - `test_duplicate_execution_rejected`: Blocks executing the same plan twice.
  - `test_execution_status_retrieval`: Tests `GET /api/execution/{repo_id}/{execution_id}`.
  - `test_original_repository_untouched`: **Crucial Invariant:** Confirms the original repository is 100% untouched.
  - `test_rollback_twice_raises_error`: Enforces rollback idempotency guard.
  - `test_task_id_not_in_plan_rejected`: Rejects patches with task IDs not in the approved plan.
- `test_validation_agents.py` (Day 6 — 52 tests):
  - **Framework Detection (9 tests):** pytest from `pytest.ini`; pytest from `conftest.py`; pytest from `pyproject.toml`; unittest from `test*.py` files; npm from `package.json` with test script; Maven from `pom.xml`; Gradle from `build.gradle`; UNKNOWN when nothing matches; UNKNOWN gracefully for missing workspace.
  - **Allowlist Enforcement (3 tests):** All returned commands match ALLOWED_COMMANDS; no shell metacharacters in commands; `package.json` without test script does not trigger npm detection.
  - **SandboxManager — Docker Unavailability (3 tests):** `ImportError` raises `SandboxUnavailableError`; daemon unreachable raises `SandboxUnavailableError`; `SandboxUnavailableError` is a proper Exception.
  - **SandboxManager — Container Config (7 tests):** `network_disabled=True`; `user="65534:65534"` (non-root); mem/cpu/pids resource limits set; `cap_drop=["ALL"]`; empty `environment` dict; container removed on exception; `timed_out=True` on timeout.
  - **ResultAnalyzer Parsing (9 tests):** pytest full summary; pytest all-passed; pytest errors-only; unittest OK; unittest FAILED; Maven summary; unparseable output is_complete=False; UNKNOWN framework returns incomplete; ANSI escape codes stripped.
  - **QualityGate Decisions (7 tests):** PASSED on good evidence; FAILED on non-zero exit; FAILED on parsed failures; BLOCKED on sandbox unavailable; INCOMPLETE on is_complete=False; INCOMPLETE on zero passed/failed; BLOCKED takes priority.
  - **TestRunnerAgent Eligibility (4 tests):** FAILED status rejected; PENDING status rejected; missing execution raises FileNotFoundError; duplicate validation rejected.
  - **TestRunnerAgent Persistence (6 tests):** Record written to disk; get_validation() returns by ID; get_report_for_execution() finds by exec ID; missing ID raises FileNotFoundError; BLOCKED when Docker unavailable; INCOMPLETE when no framework.
  - **API Endpoints (4 tests):** 400 for ineligible execution; 404 for missing execution report; 404 for missing validation ID; 202 with BLOCKED when Docker unavailable.

---

## 11. Known Limitations & Technical Notes

1. **Dynamic Imports**: Imports constructed dynamically at runtime (e.g. `importlib.import_module(var)` or `__import__(name)`) cannot be statically analyzed via AST and are marked as external/unresolved.
2. **Wildcard Imports**: `from module import *` imports are tracked as wildcard imports, but specific imported symbols are not expanded into file-level symbol tables without full runtime namespace execution.
3. **Complex Sys.path Mutations**: Runtime modifications to `sys.path.append(...)` inside project code are not executed during static analysis (by security design).
4. **AST Language Support**: Deep AST syntax extraction (functions, classes, methods) currently targets Python source files. Other languages (TypeScript, JavaScript, Go, Rust, Java) are indexed for metadata (size, line count, checksum) and will receive dedicated tree-sitter AST parsers in subsequent milestones.
5. **No Code Execution**: Under no circumstances does the Code Intelligence Engine execute or evaluate uploaded source code. All analysis is purely static and sandboxed.

---

## 12. Common Errors & Troubleshooting

### 1. `ModuleNotFoundError: No module named 'app'`
- **Cause**: Python cannot find the `app` package because the working directory or `PYTHONPATH` is not set to the `backend` folder.
- **Resolution**:
  ```powershell
  cd "C:\Sagar\Personal Project\DevPilot-AI\backend"
  $env:PYTHONPATH = "."
  ```

### 2. `Execution of scripts is disabled on this system`
- **Cause**: PowerShell's default execution policy restricts `.ps1` activation scripts.
- **Resolution**:
  ```powershell
  Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
  .\venv\Scripts\Activate.ps1
  ```

### 3. `503 Service Unavailable: Groq API key is not configured`
- **Cause**: The `GROQ_API_KEY` in `backend/.env` is empty or still contains the placeholder value.
- **Resolution**: Edit `backend/.env` and replace `your_groq_api_key_here` with a valid Groq API key (`gsk_...`).

### 4. `401 Unauthorized: Invalid Groq API credentials`
- **Cause**: The API key provided has expired, been revoked, or is miscopied.
- **Resolution**: Generate a fresh API key at [console.groq.com/keys](https://console.groq.com/keys) and update `backend/.env`.

### 5. `422 Unprocessable Entity`
- **Cause**: The request body either omitted the `"prompt"` property or sent an empty / whitespace string.
- **Resolution**: Ensure the JSON body contains a non-empty string:
  ```json
  {"prompt": "Your question here"}
  ```

---

## 13. Project Roadmap

- **Day 1**: Backend Foundation & Groq API Integration (`openai/gpt-oss-120b`). *(Completed)*
- **Day 2**: Repository Analysis Agent (Safe ZIP extraction, bloat pruning, language/framework scanner, AI summary). *(Completed)*
- **Day 3**: AST Code Parsing, Dependency Graph Extraction, Codebase Indexing & Symbol Resolution. *(Completed)*
- **Day 4**: Planning & Supervisor Multi-Agent System (Task decomposition and step verification). *(Completed)*
- **Day 5**: Code Generation Agent & Safe Patch Execution Engine (unified diffs, isolated workspaces, rollback). *(Completed)*
- **Day 6**: Automated Testing, Docker Sandbox Execution & Quality Gate. *(Completed)*
- **Day 7**: Frontend Dashboard (React/Vite workspace interface).
- **Day 8**: GitHub Integration & PR Automation.

---

## 14. Day 6 — Automated Testing, Docker Sandbox & Quality Gate

### Architecture

```
POST /api/validation/{repo_id}/{exec_id}/run
        │
        ▼
TestRunnerAgent
        │
        ├─ Load execution_state.json → assert COMPLETED or PARTIALLY_COMPLETED
        ├─ Duplicate guard (in-memory + disk)
        │
        ├─ TestCommandDetector
        │        └─ Inspect workspace → (TestFramework, allowlisted command)
        │
        ├─ SandboxManager (Docker SDK)
        │        └─ Ephemeral container: non-root, no network, 512 MiB, 50% CPU, 64 PIDs
        │
        ├─ ResultAnalyzer
        │        └─ Regex parse stdout/stderr → ParsedTestResult (passed/failed/errors/skipped)
        │
        ├─ QualityGate (deterministic — no LLM)
        │        └─ PASSED | FAILED | BLOCKED | INCOMPLETE
        │
        └─ LLMService (optional) → llm_explanation (never influences decision)
                │
                └─ Persist ValidationRecord to workspace/{repo_id}/validations/{id}.json
```

### Supported Test Frameworks

| Framework | Detection Signal | Pinned Docker Image (Tag) | Command |
|-----------|-----------------|---------------------------|---------|
| **pytest** | `pytest.ini`, `conftest.py`, `pyproject.toml [tool.pytest.ini_options]`, `setup.cfg [tool:pytest]` | `devpilot/python-test-runner:3.11.9` | `pytest --tb=short -v --no-header` |
| **unittest** | `test*.py` files (fallback) | `devpilot/python-test-runner:3.11.9` | `python -m unittest discover -v` |
| **npm test** | `package.json` with `"test"` script | `node:20.15.0-slim@sha256:b5e567dc37677a1485cec21e2f0c0df517c7afe40c1ebc28248c41520c77b3d0` | `npm test` |
| **Maven** | `pom.xml` | `devpilot/maven-test-runner:3.9.8` | `mvn test -B` |
| **Gradle** | `build.gradle` or `build.gradle.kts` | `devpilot/gradle-test-runner:8.8` | `gradle test --no-daemon --console=plain --project-cache-dir /tmp/.gradle-project` |

#### Building the Dedicated Sandbox Runner Images

Python, Maven, and Gradle validation use dedicated local hardened images built from `backend/docker/` with verified immutable `@sha256` base digests and pre-seeded offline dependencies (`SandboxManager` fails closed if a local `devpilot/*` image is missing rather than pulling from public Docker Hub):

- **Python (`devpilot/python-test-runner:3.11.9`)**: Base `python:3.11.9-slim@sha256:8fb099199b9f2d70342674bd9dbccd3ed03a258f26bbd1d556822c6dfc60c317` with `pytest==9.2.0`.
- **Maven (`devpilot/maven-test-runner:3.9.8`)**: Base `maven:3.9.8-eclipse-temurin-21-alpine@sha256:1a31b9e369cdd05d6a788858abd54e9cee3cd26863ca987e4d65d8262f43cc1d`, offline local cache `/opt/maven-repo`, and `devpilot-readonly-ext.jar` redirecting `project.build.directory` to `/tmp/maven-target/`.
- **Gradle (`devpilot/gradle-test-runner:8.8`)**: Base `gradle:8.8-jdk21-alpine@sha256:77c9c2b3386870f175c0350b19607d488f7578d0c5efdc20d37b0f5fd1376691`, read-only dependency cache `GRADLE_RO_DEP_CACHE=/opt/gradle-cache/caches`, init script `/opt/gradle/init.d/devpilot.gradle`, and `/tmp/gradle-build/`.

```powershell
cd "C:\Sagar\Personal Project\DevPilot-AI"
docker build -t devpilot/python-test-runner:3.11.9 -f backend/docker/python-test-runner.Dockerfile backend/docker
docker build -t devpilot/maven-test-runner:3.9.8 -f backend/docker/maven-test-runner.Dockerfile backend/docker
docker build -t devpilot/gradle-test-runner:8.8 -f backend/docker/gradle-test-runner.Dockerfile backend/docker
```

#### Image Integrity & Digest Pinning Procedure

`FRAMEWORK_IMAGES` strictly rejects unpinned or `:latest` tags via `SandboxManager._validate_image_reference()` and supports immutable `@sha256:<digest>` pinning. To resolve and pin official multi-arch digests in an environment with Docker Desktop running:

```powershell
# Resolve the official RepoDigest / manifest list digest for each image
docker pull python:3.11.9-slim
docker inspect --format='{{index .RepoDigests 0}}' python:3.11.9-slim

# Or inspect manifest digest directly without pulling full layers
docker buildx imagetools inspect python:3.11.9-slim
```

Once resolved, update `FRAMEWORK_IMAGES` in `backend/app/agents/test_command_detector.py` to `<image>:<tag>@sha256:<64-hex-digest>` for cryptographic reproducibility.

> **Verification Distinction:** All container configuration parameters, path rules, command allowlisting, concurrent bounded streaming, and fail-closed timeout/cleanup behavior are verified via mocked unit & adversarial tests (`TestDockerSecurityConfiguration30Properties`, `TestAdversarialSecuritySimulations`, `TestPhase3To6SecurityGapCoverage`). Live kernel/daemon enforcement (`TestLiveDockerIntegration`) requires Docker Desktop with Linux containers to be running and is explicitly separated.

### Docker Security Configuration & Hardening (Defense-in-Depth)

DevPilot AI executes untrusted repository code inside Docker containers with strict defense-in-depth isolation. **Untrusted code NEVER executes directly on the host machine, and host fallback is strictly prohibited.**

| Security Control | Implementation | Threat Mitigated |
|---|---|---|
| **Zero Host Execution** | Hard failure (`BLOCKED` decision) if Docker is unavailable | Host filesystem, process, and credential compromise |
| **Workspace Confinement** | Strict path validation restricting mounts to dedicated execution root; symlink and junction verification; blocks `..` traversal, filesystem root `/` or `C:\`, Windows named pipes, Docker socket paths, and sensitive system directories | Host path traversal, arbitrary directory mounting, host overwrite |
| **Non-Root Execution** | `user="65534:65534"` (`nobody:nogroup`) | In-container privilege escalation and host root mapping |
| **Linux Capability Drop** | `cap_drop=["ALL"]` | Kernel exploits, raw sockets, process ptrace, file permission overrides |
| **Privilege Escalation Defense** | `security_opt=["no-new-privileges:true"]`, `privileged=False` | `setuid`/`setgid` binary execution and container breakout |
| **Network Isolation** | `network_disabled=True`, `network_mode="none"` | Data exfiltration, reverse shells, SSRF, network lateral movement |
| **Root Filesystem Protection** | `read_only=True` | In-container binary tampering, backdoor persistence |
| **Restricted Writable Caches** | `tmpfs` mounts: `/tmp:size=64m,exec,mode=1777`, `/.pytest_cache:size=16m,mode=1777`, `/.cache:size=16m,mode=1777` | Disk exhaustion, cross-run persistence |
| **Resource Quotas** | `mem_limit="512m"`, `cpu_quota=50000`, `cpu_period=100000`, `pids_limit=64` | Denial of service via memory exhaustion, CPU starvation, fork bombs |
| **Timeout Termination** | Real wall-clock execution deadline tracking (`time.monotonic()`), distinguishing genuine timeouts from client socket read errors; immediate SIGKILL escalation, wait for termination, exit code 124 | Infinite loops, hanging test processes |
| **Bounded Output Streaming** | Chunk-by-chunk stream capture with 1 MiB hard ceiling independently for `stdout` and `stderr`; terminates runaway output generators and appends explicit truncation markers | Host memory exhaustion from high-volume log spam |
| **Container Lifecycle & Cleanup** | Unique execution UUIDs, process PID labels, creation timestamps (`app=devpilot-ai`, `managed-by=sandbox-manager`); guaranteed removal in `finally` blocks; active container protection; retryable failed cleanups queue; and stale orphan reaper | Resource leaks and orphaned container accumulation |
| **Environment Cleansing** | `environment={}` (empty environment dict) | Host environment variables, API keys, and secrets leakage |
| **Exact Command Allowlisting** | Exact argument matching against `ALLOWED_COMMANDS` / `ALLOWED_EXACT_COMMANDS` for each framework; rejects modified flags, unauthorized arguments, and shell metacharacters `[;&|><`$\n\r()\[\]{}*?~]` | Command injection, arbitrary script execution, parameter tampering |
| **Atomic Concurrency Guard** | Thread-safe `_in_progress_validations` set with locking | Race conditions and concurrent duplicate validation runs |

### Quality Gate Decision Rules

| Priority | Condition | Decision | Explanation |
|----------|-----------|---------|-------------|
| 1 | `sandbox_blocked=True` | **BLOCKED** | Infrastructure or Docker unavailable / security violation |
| 2 | `exit_code != 0` or `failed > 0` or `errors > 0` | **FAILED** | Confirmed test failure — **never masked by incomplete parsing** |
| 3 | `execution_status == PARTIALLY_COMPLETED` | **INCOMPLETE** | Partial implementation cannot be verified as full success |
| 4 | `not parsed.is_complete` or `passed == 0` | **INCOMPLETE** | Exit code was 0 but no test evidence was detected |
| 5 | `exit_code == 0 and is_complete and passed > 0 and failed == 0 and errors == 0 and execution_status == COMPLETED` | **PASSED** | Fully verified successful test run on completed implementation |

> **Important:** The LLM never influences `quality_gate_decision`. It only produces `llm_explanation` after the decision is deterministically determined.

### Dependency Preparation & Network Policy

DevPilot AI runs tests in a zero-trust, network-isolated sandbox (`network_disabled=True`).
- **Python:** Standard library test suites run out-of-the-box. Third-party packages must be vendored (e.g. pre-packaged wheels) or built into custom base images.
- **Node.js:** Repositories must vendor their `node_modules`. DevPilot AI **never** runs `npm install` on the host to protect against malicious `preinstall`/`postinstall` lifecycle scripts.
- **Java (Maven / Gradle):** Repositories must vendor dependencies or include a populated local `.m2`/gradle cache.
- **Unsupported Scenarios:** Tests that make live external network calls, download dependencies at test runtime, or require external database servers are not supported in this offline sandbox.

### API Endpoints (Day 6)

| Method | Path | Status | Description |
|--------|------|--------|-------------|
| `POST` | `/api/validation/{repo_id}/{exec_id}/run` | 202 | Run Docker sandbox tests |
| `GET` | `/api/validation/{repo_id}/{validation_id}` | 200 | Lightweight status |
| `GET` | `/api/validation/{repo_id}/{exec_id}/report` | 200 | Full report with output |

**Example request:**
```bash
curl -X POST http://localhost:8000/api/validation/{repo_id}/{exec_id}/run \
     -H "Content-Type: application/json" \
     -d '{"run_notes": "Post-Day-5 quality check"}'
```

**Example response:**
```json
{
  "validation_id": "a1b2c3d4-...",
  "quality_gate_decision": "PASSED",
  "framework": "pytest",
  "execution_status": "COMPLETED",
  "execution_scope": "FULL",
  "parsed_result": {"passed": 47, "failed": 0, "errors": 0, "skipped": 1, "is_complete": true},
  "duration_seconds": 12.4,
  "message": "Quality gate passed — all tests passed."
}
```

### Running Tests

```powershell
# Full suite across all Days 1 to 6
cd "C:\Sagar\Personal Project"
$env:PYTHONPATH = "DevPilot-AI/backend"
python -m pytest "DevPilot-AI/backend/tests" -v

# Day 6 validation agent tests only
python -m pytest "DevPilot-AI/backend/tests/test_validation_agents.py" -v

# Real Docker integration test
python -m pytest "DevPilot-AI/backend/tests/test_docker_integration.py" -v
```

> **Note on Docker Integration:** All unit tests mock Docker so that CI can run without Docker installed. The dedicated `test_docker_integration.py` file probes host Docker availability and tests live container runs if Docker is running, or asserts the `BLOCKED` safety invariant without host execution if Docker is offline.

