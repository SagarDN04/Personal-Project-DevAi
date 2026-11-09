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
│   │   │       ├── ai_routes.py         # AI endpoints: POST /api/ai/chat
│   │   │       └── repository_routes.py # Ingestion endpoints: POST /api/repository/upload
│   │   │
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   ├── llm_service.py           # Reusable Groq LLM service & custom exception mapping
│   │   │   └── repository_service.py    # Safe ZIP extraction, scanner, and Groq summarizer
│   │   │
│   │   ├── schemas/
│   │   │   ├── __init__.py
│   │   │   ├── ai_schema.py             # Chat and Health Pydantic schemas
│   │   │   └── repository_schema.py     # Repository analysis & structural schemas
│   │   │
│   │   └── core/
│   │       ├── __init__.py
│   │       └── config.py         # App settings, workspace paths, API key masking
│   │
│   ├── tests/
│   │   ├── __init__.py
│   │   ├── conftest.py           # Pytest fixtures and mock client configurations
│   │   ├── test_health.py        # Tests for /, /health, /docs, /openapi.json
│   │   ├── test_ai_routes.py     # Tests for /api/ai/chat (validation, errors, CORS)
│   │   ├── test_llm_service.py   # Unit tests for LLMService and credential safety
│   │   ├── test_live_groq.py     # Live Groq API integration test
│   │   └── test_repository_routes.py # Tests for ZIP upload, Zip Slip defense, and scanner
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

---

## 11. Common Errors & Troubleshooting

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

## 12. Future Milestones Roadmap

- **Day 2**: LangGraph Integration & Multi-Agent State Graph Foundation.
- **Day 3**: Repository Analysis Agent (AST parsing, dependency graphs, project scanning).
- **Day 4**: Planning & Supervisor Agents (task breakdown and step verification).
- **Day 5**: Developer & Debugging Agents (code generation and test failure fixing).
- **Day 6**: Testing & Code Review Agents (automated test authoring, style linting).
- **Day 7**: Sandboxed Execution (Docker container execution & Git integration).
- **Day 8**: Frontend Dashboard (React/Vite workspace interface).

