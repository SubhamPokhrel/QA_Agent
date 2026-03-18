"""
Bug Report Models and Reporter
Generates structured bug reports in multiple formats
"""

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional
from pathlib import Path


@dataclass
class BugReport:
    id: str
    session_id: str
    title: str
    severity: str  # critical | high | medium | low
    category: str  # security | functionality | ux | performance | accessibility
    description: str
    steps_to_reproduce: list[str] = field(default_factory=list)
    expected: str = ""
    actual: str = ""
    recommendation: str = ""
    screenshot: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict:
        return asdict(self)

    def to_markdown(self) -> str:
        severity_emoji = {
            "critical": "🔴",
            "high": "🟠",
            "medium": "🟡",
            "low": "🟢",
        }.get(self.severity.lower(), "⚪")

        category_emoji = {
            "security": "🔐",
            "functionality": "⚙️",
            "ux": "🎨",
            "performance": "⚡",
            "accessibility": "♿",
        }.get(self.category.lower(), "📌")

        steps = "\n".join(f"   {i+1}. {s}" for i, s in enumerate(self.steps_to_reproduce))

        return f"""
## {severity_emoji} {self.id}: {self.title}

| Field | Value |
|-------|-------|
| **Severity** | {self.severity.upper()} |
| **Category** | {category_emoji} {self.category} |
| **Found At** | {self.timestamp} |

### Description
{self.description}

### Steps to Reproduce
{steps if steps else "   1. See description above"}

### Expected Behavior
{self.expected}

### Actual Behavior
{self.actual}

### Recommendation
{self.recommendation}

---
"""


class BugReporter:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.output_dir = Path(f"reports/{session_id}")
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def generate_report(
        self,
        feature_description: str,
        url: str,
        bugs: list[BugReport],
        test_cases: list[dict],
        exploration_log: list[str],
    ) -> dict:
        """Generate comprehensive QA report in multiple formats."""

        # Summary stats
        severity_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        category_counts = {}
        for bug in bugs:
            sev = bug.severity.lower()
            if sev in severity_counts:
                severity_counts[sev] += 1
            cat = bug.category.lower()
            category_counts[cat] = category_counts.get(cat, 0) + 1

        report = {
            "session_id": self.session_id,
            "timestamp": datetime.now().isoformat(),
            "feature": feature_description,
            "url": url,
            "summary": {
                "total_bugs": len(bugs),
                "by_severity": severity_counts,
                "by_category": category_counts,
                "total_test_cases": len(test_cases),
                "exploration_steps": len(exploration_log),
                "risk_level": self._calculate_risk(severity_counts),
            },
            "bugs": [b.to_dict() for b in bugs],
            "test_cases": test_cases,
            "exploration_log": exploration_log,
        }

        # Save JSON report
        json_path = self.output_dir / "report.json"
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)

        # Save Markdown report
        md_path = self.output_dir / "report.md"
        self._write_markdown(md_path, report, bugs, test_cases, exploration_log)

        # Save test cases as pytest file
        pytest_path = self.output_dir / "test_generated.py"
        self._write_pytest(pytest_path, feature_description, test_cases)

        print(f"\n📁 Reports saved to: {self.output_dir}/")
        print(f"   • report.json")
        print(f"   • report.md")
        print(f"   • test_generated.py")

        return report

    def _calculate_risk(self, severity_counts: dict) -> str:
        if severity_counts["critical"] > 0:
            return "CRITICAL - Do not ship"
        elif severity_counts["high"] > 2:
            return "HIGH - Requires immediate attention"
        elif severity_counts["high"] > 0:
            return "MEDIUM - Address before release"
        elif severity_counts["medium"] > 0:
            return "LOW - Monitor and plan fixes"
        else:
            return "MINIMAL - Good to ship"

    def _write_markdown(self, path: Path, report: dict, bugs: list[BugReport], test_cases: list[dict], log: list[str]):
        risk_emoji = {
            "CRITICAL": "🚨",
            "HIGH": "🔴",
            "MEDIUM": "🟠",
            "LOW": "🟡",
            "MINIMAL": "✅",
        }.get(report["summary"]["risk_level"].split(" ")[0], "📊")

        content = f"""# 🤖 AI QA Agent Report

**Session ID:** `{report['session_id']}`  
**Generated:** {report['timestamp']}  
**Feature:** {report['feature']}  
**URL:** {report['url']}

---

## Executive Summary

{risk_emoji} **Risk Level:** {report['summary']['risk_level']}

| Metric | Count |
|--------|-------|
| 🐛 Total Bugs | **{report['summary']['total_bugs']}** |
| 🔴 Critical | {report['summary']['by_severity']['critical']} |
| 🟠 High | {report['summary']['by_severity']['high']} |
| 🟡 Medium | {report['summary']['by_severity']['medium']} |
| 🟢 Low | {report['summary']['by_severity']['low']} |
| 📋 Test Cases | {report['summary']['total_test_cases']} |

---

## Bug Reports
"""
        for bug in bugs:
            content += bug.to_markdown()

        content += "\n## Test Cases\n\n"
        for i, tc in enumerate(test_cases, 1):
            content += f"### TC-{i:03d}: {tc.get('name', 'Test Case')}\n"
            content += f"**Type:** {tc.get('type', 'functional')}  \n"
            content += f"**Priority:** {tc.get('priority', 'medium')}  \n\n"
            content += f"{tc.get('description', '')}\n\n"
            if tc.get("steps"):
                content += "**Steps:**\n"
                for step in tc["steps"]:
                    content += f"- {step}\n"
            content += f"\n**Expected:** {tc.get('expected', '')}\n\n---\n"

        content += "\n## Exploration Log\n\n```\n"
        for entry in log:
            content += f"{entry}\n"
        content += "```\n"

        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    def _write_pytest(self, path: Path, feature: str, test_cases: list[dict]):
        """Generate executable pytest test file."""
        content = f'''"""
Auto-generated pytest tests for: {feature}
Generated by AI QA Agent on {datetime.now().isoformat()}
Run with: pytest {path.name} -v
"""

import pytest
from playwright.sync_api import sync_playwright, Page


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    context = browser.new_context()
    page = context.new_page()
    yield page
    context.close()

'''
        for i, tc in enumerate(test_cases, 1):
            name = tc.get("name", f"test_case_{i}").lower().replace(" ", "_").replace("-", "_")
            name = "".join(c for c in name if c.isalnum() or c == "_")
            description = tc.get("description", "")
            steps = tc.get("steps", [])
            expected = tc.get("expected", "")

            content += f'''
def test_{name}(page: Page):
    """
    {description}
    Expected: {expected}
    """
    # TODO: Implement test steps
'''
            for step in steps:
                content += f'    # {step}\n'
            content += '    pass\n'

        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
