# 🤖 AI QA Agent — Autonomous Web Tester

An autonomous QA testing agent that uses a **local LLM via Ollama** + **Playwright browser automation** to explore web apps, find bugs, generate test cases, and write structured bug reports — all without manual intervention.

```
Input:  "Test new login feature"

Output:
  🔴 BUG-001: Password reset link broken (404)          [HIGH]
  🟠 BUG-002: Login rate limiting missing                [HIGH]  
  🔴 BUG-003: SQL injection in login form               [CRITICAL]
  🟡 BUG-004: Error message reveals valid email addresses [MEDIUM]
  🟡 BUG-005: MD5 password hashing (insecure)           [MEDIUM]
  
  📋 12 test cases generated
  📄 Full report saved to reports/
```

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    QA Agent Loop                         │
│                                                          │
│  Feature Description                                     │
│         │                                                │
│         ▼                                                │
│  ┌─────────────┐    ┌──────────────┐   ┌─────────────┐ │
│  │   Ollama    │◄──►│  QA Agent    │◄──►│  Playwright │ │
│  │  (LLM)      │    │  Orchestrator│   │  Browser    │ │
│  └─────────────┘    └──────────────┘   └─────────────┘ │
│         │                  │                  │          │
│         ▼                  ▼                  ▼          │
│    Plan Actions       Find Bugs          Execute Steps   │
│    Generate Tests     Analyze State      Take Screenshots│
│                                                          │
│         └──────────────────┴──────────────────┘         │
│                             │                            │
│                             ▼                            │
│                      Bug Reports (.md, .json)            │
│                      Test Cases (.py pytest)             │
└─────────────────────────────────────────────────────────┘
```

---

## Setup

### 1. Install Ollama & pull a model
```bash
# Install Ollama from https://ollama.ai
curl -fsSL https://ollama.ai/install.sh | sh

# Pull a model (choose one)
ollama pull llama3.2        # Recommended - fast & capable
ollama pull mistral         # Great for code analysis  
ollama pull codellama       # Best for security testing
ollama pull llama3.1:8b     # Larger, more thorough

# Start Ollama server
ollama serve
```

### 2. Install Python dependencies
```bash
cd qa-agent
pip install -r requirements.txt
playwright install chromium
```

### 3. Start the demo app (optional)
```bash
python demo_app.py
# Runs on http://localhost:5000 with intentional bugs
```

---

## Usage

### Basic usage
```bash
python main.py \
  --url http://localhost:5000 \
  --feature "Test the login and authentication system"
```

### With options
```bash
python main.py \
  --url https://your-app.com \
  --feature "Test user registration and email verification" \
  --model mistral \
  --no-headless \       # Show browser window
  --output results.json
```

### Use as Python library
```python
import asyncio
from agent import QAAgent

async def run_tests():
    agent = QAAgent(model="llama3.2", headless=True)
    report = await agent.run(
        feature_description="Test the checkout flow",
        url="http://localhost:3000/checkout"
    )
    
    print(f"Found {report['summary']['total_bugs']} bugs")
    print(f"Risk level: {report['summary']['risk_level']}")
    
    for bug in report['bugs']:
        print(f"[{bug['severity'].upper()}] {bug['title']}")

asyncio.run(run_tests())
```

---

## Output

The agent generates three files per session in `reports/<session_id>/`:

| File | Description |
|------|-------------|
| `report.md` | Human-readable bug report with severity, steps, recommendations |
| `report.json` | Machine-readable structured data for CI/CD integration |
| `test_generated.py` | Executable pytest test stubs auto-generated from findings |

### Example report.md output
```markdown
## 🔴 BUG-001: Password Reset Link Returns 404

| Field     | Value           |
|-----------|-----------------|
| Severity  | HIGH            |
| Category  | 🔐 security     |

### Description
The /forgot-password endpoint returns HTTP 404. Users cannot reset 
their passwords, which is a critical functionality gap.

### Steps to Reproduce
1. Navigate to login page
2. Click "Forgot Password?" link
3. Observe HTTP 404 error

### Expected Behavior
A password reset form should be displayed

### Actual Behavior  
HTTP 404 Not Found error page

### Recommendation
Implement password reset flow with email verification tokens
```

---

## Agent Capabilities

| Capability | Details |
|-----------|---------|
| 🔍 **Exploration** | Autonomous page traversal, form interaction, navigation |
| 🐛 **Bug Detection** | Functional, security, UX, performance, accessibility |
| 🔐 **Security Testing** | XSS, SQL injection, auth bypass, session issues |
| 📋 **Test Generation** | Formal test cases with steps, data, expected outcomes |
| 📄 **Reporting** | Markdown, JSON, pytest-ready test files |
| 🔄 **Multi-round** | Iterative exploration across multiple page states |

---

## Models Comparison

| Model | Speed | Quality | Best For |
|-------|-------|---------|----------|
| `llama3.2` | ⚡⚡⚡ | ⭐⭐⭐ | General QA, quick scans |
| `mistral` | ⚡⚡ | ⭐⭐⭐⭐ | Security analysis |
| `codellama` | ⚡⚡ | ⭐⭐⭐⭐ | Code-heavy applications |
| `llama3.1:8b` | ⚡ | ⭐⭐⭐⭐⭐ | Deep, thorough analysis |

---

## CI/CD Integration

```yaml
# .github/workflows/qa-agent.yml
- name: Run AI QA Agent
  run: |
    ollama serve &
    ollama pull llama3.2
    python main.py \
      --url ${{ env.STAGING_URL }} \
      --feature "${{ github.event.pull_request.title }}" \
      --output qa-report.json
    
- name: Upload QA Report
  uses: actions/upload-artifact@v3
  with:
    name: qa-report
    path: qa-report.json
```

---

## Project Structure

```
qa-agent/
├── main.py              # CLI entry point
├── demo_app.py          # Demo Flask app with intentional bugs
├── requirements.txt     
├── agent/
│   ├── __init__.py
│   ├── qa_agent.py      # Core agent loop + browser automation
│   ├── bug_reporter.py  # Bug models + report generation
│   └── test_generator.py # LLM-powered test case generation
└── reports/             # Generated reports (auto-created)
    └── <session_id>/
        ├── report.md
        ├── report.json
        └── test_generated.py
```
