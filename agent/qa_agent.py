"""
AI QA Agent - Autonomous Testing System
Uses Ollama (local LLM) + Playwright for browser automation
"""

import asyncio
import json
import re
import time
import warnings
from datetime import datetime
from typing import Optional
from playwright.async_api import async_playwright, Page, Browser
import httpx
from .bug_reporter import BugReport, BugReporter
from .test_generator import TestCaseGenerator


OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL = "llama3.2"

# Canonical bug topics — any bug whose title/description matches one of these
# keywords is considered the SAME bug as an already-recorded one.
BUG_TOPICS = {
    "sql_injection":     ["sql injection", "sql inject", "sqli", "' or '1'='1"],
    "xss":               ["xss", "cross-site scripting", "script inject", "unsanitized"],
    "csrf":              ["csrf", "cross-site request forgery", "csrf token", "csrf protection"],
    "rate_limiting":     ["rate limit", "brute force", "brute-force", "lockout", "throttl"],
    "md5_hashing":       ["md5", "weak hash", "weak password hash", "password hash"],
    "session_logout":    ["session invalid", "session not invalid", "logout session", "session hijack"],
    "password_reset":    ["password reset", "forgot password", "reset page", "/forgot-password"],
    "email_enumeration": ["email exist", "reveal.*email", "account found", "email enumerat",
                          "information disclosure", "user enumerat"],
}


def _bug_topic(bug_data: dict) -> Optional[str]:
    """Return the canonical topic key for a bug, or None if unrecognised."""
    haystack = (
        (bug_data.get("title") or "") + " " +
        (bug_data.get("description") or "")
    ).lower()
    for topic, keywords in BUG_TOPICS.items():
        if any(re.search(kw, haystack) for kw in keywords):
            return topic
    return None


class QAAgent:
    def __init__(self, model: str = DEFAULT_MODEL, headless: bool = True):
        self.model = model
        self.headless = headless
        self.browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self.bugs: list[BugReport] = []
        self._seen_topics: set[str] = set()   # tracks canonical topics already recorded
        self._seen_titles: set[str] = set()   # fallback exact-title dedup
        self.test_cases: list[dict] = []
        self.exploration_log: list[str] = []
        self.session_id = datetime.now().strftime("%Y%m%d_%H%M%S")

    # ──────────────────────────────────────────────
    # LLM Interface
    # ──────────────────────────────────────────────

    async def ask_llm(self, prompt: str, system: str = "") -> str:
        payload = {
            "model": self.model,
            "prompt": prompt,
            "system": system or self._default_system_prompt(),
            "stream": False,
        }
        async with httpx.AsyncClient(timeout=120) as client:
            try:
                resp = await client.post(f"{OLLAMA_BASE_URL}/api/generate", json=payload)
                resp.raise_for_status()
                return resp.json().get("response", "")
            except httpx.ConnectError:
                raise RuntimeError("Cannot connect to Ollama. Start it with: ollama serve")

    def _default_system_prompt(self) -> str:
        return (
            "You are an expert QA engineer. Respond ONLY with valid JSON. "
            "Never add explanation, markdown, or code fences. "
            "All string values in JSON must use escaped quotes (\\\"not\\\") inside them."
        )

    def _extract_json_array(self, text: str) -> list:
        """Robustly extract a JSON array from LLM output, fixing common issues."""
        if not text:
            return []

        text = re.sub(r'```(?:json)?', '', text).strip().rstrip('`').strip()

        def fix_quotes(s: str) -> str:
            result, i = [], 0
            while i < len(s):
                if s[i] == '"':
                    j = i + 1
                    inner = []
                    while j < len(s):
                        if s[j] == '\\':
                            inner.append(s[j])
                            inner.append(s[j+1] if j+1 < len(s) else '')
                            j += 2
                        elif s[j] == '"':
                            k = j + 1
                            while k < len(s) and s[k] == ' ':
                                k += 1
                            if k >= len(s) or s[k] in (':',',',']','}','\n','\r'):
                                break
                            else:
                                inner.append('\\"')
                                j += 1
                        else:
                            inner.append(s[j])
                            j += 1
                    result.append('"')
                    result.extend(inner)
                    result.append('"')
                    i = j + 1
                else:
                    result.append(s[i])
                    i += 1
            return ''.join(result)

        for candidate_text in [text, fix_quotes(text)]:
            try:
                r = json.loads(candidate_text)
                if isinstance(r, list):
                    return r
            except json.JSONDecodeError:
                pass

        start, end = text.find('['), text.rfind(']')
        if start != -1 and end > start:
            for candidate_text in [text[start:end+1], fix_quotes(text[start:end+1])]:
                try:
                    r = json.loads(candidate_text)
                    if isinstance(r, list):
                        return r
                except json.JSONDecodeError:
                    pass

        # Last resort: extract individual objects
        objects, depth, obj_start = [], 0, None
        for i, ch in enumerate(text):
            if ch == '{':
                if depth == 0:
                    obj_start = i
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0 and obj_start is not None:
                    chunk = text[obj_start:i+1]
                    for attempt in [chunk, fix_quotes(chunk)]:
                        try:
                            objects.append(json.loads(attempt))
                            break
                        except json.JSONDecodeError:
                            pass
                    obj_start = None
        return objects

    # ──────────────────────────────────────────────
    # Deduplication
    # ──────────────────────────────────────────────

    def _is_duplicate(self, bug_data: dict) -> bool:
        """Return True if this bug has already been recorded."""
        topic = _bug_topic(bug_data)
        if topic and topic in self._seen_topics:
            return True
        title = (bug_data.get("title") or "").strip().lower()
        if title in self._seen_titles:
            return True
        return False

    def _register_bug(self, bug_data: dict):
        """Mark this bug as seen so future duplicates are caught."""
        topic = _bug_topic(bug_data)
        if topic:
            self._seen_topics.add(topic)
        title = (bug_data.get("title") or "").strip().lower()
        self._seen_titles.add(title)

    # ──────────────────────────────────────────────
    # Browser
    # ──────────────────────────────────────────────

    async def launch_browser(self, url: str):
        playwright = await async_playwright().start()
        self.browser = await playwright.chromium.launch(headless=self.headless)
        context = await self.browser.new_context(viewport={"width": 1280, "height": 720})
        self.page = await context.new_page()
        self.page.set_default_timeout(10000)
        print(f"🌐 Navigating to {url}")
        await self.page.goto(url, wait_until="domcontentloaded")
        await asyncio.sleep(1)
        self.exploration_log.append(f"Opened URL: {url}")

    async def get_page_snapshot(self) -> dict:
        title = await self.page.title()
        url = self.page.url
        elements = await self.page.evaluate("""() => {
            const results = [];
            const seen = new Set();
            document.querySelectorAll('input, button, a, select, textarea').forEach((el, gi) => {
                const rect = el.getBoundingClientRect();
                if (rect.width === 0 || rect.height === 0) return;
                if (el.type === 'hidden') return;
                let selector = null;
                if (el.id) {
                    selector = '#' + CSS.escape(el.id);
                } else if (el.name) {
                    selector = el.tagName.toLowerCase() + '[name="' + el.name + '"]';
                } else if (el.placeholder) {
                    selector = el.tagName.toLowerCase() + '[placeholder="' + el.placeholder + '"]';
                } else if (el.type && el.type !== 'text') {
                    selector = el.tagName.toLowerCase() + '[type="' + el.type + '"]';
                } else {
                    const siblings = Array.from(el.parentElement
                        ? el.parentElement.querySelectorAll(el.tagName.toLowerCase()) : []);
                    selector = el.tagName.toLowerCase() + ':nth-of-type(' + (siblings.indexOf(el)+1) + ')';
                }
                if (seen.has(selector)) selector = selector + ':nth-child(' + (gi+1) + ')';
                seen.add(selector);
                results.push({
                    selector, tag: el.tagName.toLowerCase(),
                    type: el.type || '',
                    text: (el.innerText || el.value || el.placeholder || '').trim().slice(0, 80),
                    href: el.href || '',
                    name: el.name || '',
                    id: el.id || '',
                    placeholder: el.placeholder || '',
                });
            });
            return results.slice(0, 40);
        }""")
        valid_elements = []
        for el in elements:
            try:
                if await self.page.locator(el["selector"]).count() > 0:
                    valid_elements.append(el)
                else:
                    fb = None
                    if el.get("placeholder"):
                        fb = f'[placeholder="{el["placeholder"]}"]'
                    elif el.get("name"):
                        fb = f'[name="{el["name"]}"]'
                    if fb and await self.page.locator(fb).count() > 0:
                        el["selector"] = fb
                        valid_elements.append(el)
            except Exception:
                pass
        errors = []
        self.page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        body_text = await self.page.evaluate("() => document.body.innerText.slice(0, 2000)")
        return {"title": title, "url": url, "elements": valid_elements,
                "body_text": body_text, "errors": errors}

    async def _resolve_selector(self, selector: str) -> Optional[str]:
        if not selector:
            return None
        try:
            if await self.page.locator(selector).count() > 0:
                return selector
        except Exception:
            pass
        fallbacks = []
        low = selector.lower()
        if "email" in low:
            fallbacks += ['input[type="email"]', '[name="email"]', '[placeholder*="mail"]']
        if "password" in low:
            fallbacks += ['input[type="password"]', '[name="password"]']
        if "submit" in low or selector.strip().lower() in ("button", "button[type=submit]"):
            fallbacks += ['button[type="submit"]', 'input[type="submit"]', 'button']
        if selector.startswith("#"):
            name = selector[1:]
            fallbacks += [f'[name="{name}"]', f'[placeholder*="{name}"]']
        for fb in fallbacks:
            try:
                if await self.page.locator(fb).count() > 0:
                    print(f"   🔧 '{selector}' → '{fb}'")
                    return fb
            except Exception:
                pass
        return None

    async def perform_action(self, action: dict) -> dict:
        action_type = action.get("type")
        result = {"success": False, "error": None, "observation": ""}
        try:
            if action_type == "fill":
                selector = await self._resolve_selector(action.get("selector", ""))
                if not selector:
                    result["error"] = f"Element not found: {action.get('selector')}"
                    result["observation"] = result["error"]
                    return result
                value = action.get("value", "")
                await self.page.fill(selector, "", timeout=5000)
                await self.page.fill(selector, value, timeout=5000)
                result["observation"] = f"Filled '{selector}' with '{value[:50]}'"
                result["success"] = True

            elif action_type == "click":
                selector = await self._resolve_selector(action.get("selector", ""))
                if not selector:
                    result["error"] = f"Element not found: {action.get('selector')}"
                    result["observation"] = result["error"]
                    return result
                await self.page.click(selector, timeout=5000)
                await asyncio.sleep(1.0)
                result["observation"] = f"Clicked: {selector}"
                result["success"] = True

            elif action_type == "navigate":
                nav_url = action.get("url", "")
                await self.page.goto(nav_url, wait_until="domcontentloaded", timeout=10000)
                await asyncio.sleep(0.8)
                result["observation"] = f"Navigated to {nav_url}"
                result["success"] = True

            elif action_type == "screenshot":
                path = f"reports/screenshots/step_{int(time.time()*1000)}.png"
                await self.page.screenshot(path=path, full_page=True)
                result["observation"] = f"Screenshot: {path}"
                result["success"] = True

            elif action_type == "wait":
                ms = action.get("ms", 1000)
                await asyncio.sleep(ms / 1000)
                result["observation"] = f"Waited {ms}ms"
                result["success"] = True

            else:
                result["observation"] = f"Unknown action: {action_type}"
                return result

            await asyncio.sleep(0.3)

        except Exception as e:
            result["error"] = str(e)[:120]
            result["observation"] = f"Failed: {str(e)[:120]}"

        self.exploration_log.append(f"[{action_type}] {result['observation']}")
        return result

    # ──────────────────────────────────────────────
    # Scenario builder (deterministic — no LLM)
    # ──────────────────────────────────────────────

    def _build_scenario_actions(self, snapshot: dict) -> list[dict]:
        """
        One flat list of all actions to execute.
        Each action carries a 'scenario' label for grouping in the log.
        The LLM is only ever used for *analysis*, never for building actions.
        """
        els     = snapshot["elements"]
        inputs  = [e for e in els if e["tag"] == "input"
                   and e["type"] not in ("submit","button","hidden","checkbox","radio")]
        submits = [e for e in els if e["tag"] == "button" or e.get("type") == "submit"]
        links   = [e for e in els if e["tag"] == "a"]
        base    = self.page.url.rstrip("/")

        email_sel  = next((e["selector"] for e in inputs
                           if "email" in e["name"]+e["type"]+e["placeholder"]), None)
        pass_sel   = next((e["selector"] for e in inputs
                           if "password" in e["name"]+e["type"]+e["placeholder"]), None)
        submit_sel = submits[0]["selector"] if submits else None

        def seq(email, password, label):
            acts = [{"type": "navigate", "url": base + "/", "scenario": label, "reason": "Start fresh"}]
            if email_sel:
                acts.append({"type": "fill", "selector": email_sel, "value": email,
                              "scenario": label, "reason": f"Email: {label}"})
            if pass_sel:
                acts.append({"type": "fill", "selector": pass_sel, "value": password,
                              "scenario": label, "reason": f"Password: {label}"})
            if submit_sel:
                acts.append({"type": "click", "selector": submit_sel,
                              "scenario": label, "reason": f"Submit: {label}"})
            acts.append({"type": "screenshot", "scenario": label, "reason": f"Result: {label}"})
            return acts

        all_actions = []
        all_actions += seq("demo@test.com",            "password123",          "Happy path")
        all_actions += seq("demo@test.com",            "wrongpassword",        "Wrong password")
        all_actions += seq("' OR '1'='1' --",          "anything",             "SQL injection")
        all_actions += seq("<script>alert(1)</script>", "test",                "XSS")
        all_actions += seq("",                         "",                     "Empty fields")
        all_actions += seq("nonexistent@fake.com",     "password",             "Unknown email")

        # Dedicated page checks
        for path, label in [("/forgot-password", "Password reset page"),
                             ("/register",        "Register page"),
                             ("/dashboard",       "Dashboard without auth")]:
            all_actions += [
                {"type": "navigate",   "url": base + path, "scenario": label, "reason": f"Check {path}"},
                {"type": "screenshot", "scenario": label,  "reason": f"Screenshot {label}"},
            ]

        # Follow links on the page
        for link in links[:2]:
            label = f"Link: {link['text'][:25] or link['href'][:25]}"
            all_actions += [
                {"type": "navigate",   "url": base + "/", "scenario": label, "reason": "Back to start"},
                {"type": "click",      "selector": link["selector"], "scenario": label,
                 "reason": f"Follow {label}"},
                {"type": "screenshot", "scenario": label, "reason": "Link destination"},
            ]

        return all_actions

    # ──────────────────────────────────────────────
    # Bug analysis — called ONCE with all evidence
    # ──────────────────────────────────────────────

    async def analyze_for_bugs(self, feature_description: str,
                                all_actions: list, final_snapshot: dict) -> list[dict]:
        """
        Single LLM call with the full action log.
        Explicitly lists the known bug types so the model reports each at most once.
        """
        # Build a concise action log
        log_lines = []
        for a in all_actions:
            r = a.get("result", {})
            scenario = a.get("scenario", "")
            value    = str(a.get("value",""))[:60]
            obs      = r.get("observation","")[:100]
            ok       = "✓" if r.get("success") else "✗"
            if a["type"] == "fill":
                log_lines.append(f"  [{scenario}] fill {a.get('selector','')} = {value!r}")
            elif a["type"] == "click":
                log_lines.append(f"  [{scenario}] click {a.get('selector','')}  {ok}  → {obs}")
            elif a["type"] == "navigate":
                log_lines.append(f"  [{scenario}] navigate {a.get('url','')}  {ok}  → {obs}")
            elif a["type"] == "screenshot":
                log_lines.append(f"  [{scenario}] screenshot")
        action_log = "\n".join(log_lines)

        prompt = f"""You are a security QA analyst. Analyse the test log below and write a bug report.

Feature: {feature_description}
Final page: {final_snapshot['url']}
Page content: {final_snapshot['body_text'][:400]}

=== TEST LOG ===
{action_log}
=== END LOG ===

Write exactly ONE bug entry per issue type from this list (skip any you have no evidence for):
1. SQL injection vulnerability (did ' OR '1'='1 log in without valid credentials?)
2. XSS — cross-site scripting (was <script> input reflected or executed?)
3. Missing CSRF protection (no CSRF token in form?)
4. No rate limiting (unlimited login attempts?)
5. Weak MD5 password hashing (source code / known fact about demo app)
6. Session not invalidated on logout
7. Password reset page missing (did /forgot-password return 404?)
8. Error messages reveal email existence (different message for unknown vs wrong-password?)

Return ONLY a JSON array. One object per confirmed issue. Empty array [] if none confirmed.
[
  {{
    "title": "Exact canonical title from list above",
    "severity": "critical|high|medium|low",
    "category": "security|functionality|ux|performance|accessibility",
    "description": "Specific evidence from the test log",
    "steps_to_reproduce": ["Step 1", "Step 2"],
    "expected": "Expected behaviour",
    "actual": "What the log shows actually happened",
    "recommendation": "Concrete fix"
  }}
]"""

        response = await self.ask_llm(prompt)
        print(f"   🔎 Bug LLM ({len(response)} chars): {response[:150].strip()}")
        return self._extract_json_array(response)

    async def generate_test_cases(self, feature_description: str) -> list[dict]:
        generator = TestCaseGenerator(self)
        return await generator.generate(feature_description)

    # ──────────────────────────────────────────────
    # Main entry point
    # ──────────────────────────────────────────────

    async def run(self, feature_description: str, url: str) -> dict:
        import os
        os.makedirs("reports/screenshots", exist_ok=True)

        print(f"\n{'='*60}")
        print(f"🤖 QA Agent Starting")
        print(f"📋 Feature: {feature_description}")
        print(f"🌐 URL: {url}")
        print(f"{'='*60}\n")

        await self.launch_browser(url)

        snapshot = await self.get_page_snapshot()
        print(f"📄 Page: {snapshot['title']} ({snapshot['url']})")
        print(f"🎯 Elements: {[e['selector'] for e in snapshot['elements']]}\n")

        actions = self._build_scenario_actions(snapshot)
        print(f"📋 {len(actions)} actions across {len(set(a.get('scenario','') for a in actions))} scenarios\n")

        all_actions_taken = []
        current_scenario = None

        for action in actions:
            scenario = action.get("scenario", "")
            if scenario != current_scenario:
                current_scenario = scenario
                print(f"\n🔍 Scenario: {scenario}")

            sel = action.get("selector") or action.get("url") or "(screenshot)"
            print(f"   ▶️  {action['type']:10} {str(sel)[:50]}")
            result = await self.perform_action(action)
            all_actions_taken.append({**action, "result": result})
            if result["success"]:
                print(f"       ✅ {result['observation'][:80]}")
            else:
                print(f"       ❌ {result.get('error', result['observation'])[:80]}")

        # ── Single analysis pass with full evidence ──
        print(f"\n🐛 Analysing all {len(all_actions_taken)} actions for bugs...")
        final_snap = await self.get_page_snapshot()
        raw_bugs   = await self.analyze_for_bugs(feature_description, all_actions_taken, final_snap)

        for bug_data in raw_bugs:
            if self._is_duplicate(bug_data):
                print(f"   ⏭  Skipping duplicate: {bug_data.get('title','')[:60]}")
                continue
            try:
                bug = BugReport(
                    id=f"BUG-{len(self.bugs)+1:03d}",
                    session_id=self.session_id,
                    **bug_data,
                )
                self.bugs.append(bug)
                self._register_bug(bug_data)
                print(f"   🚨 [{bug.severity.upper()}] {bug.title}")
            except Exception as e:
                print(f"   ⚠️  Could not parse bug: {e}")

        print(f"\n📐 Generating test cases...")
        self.test_cases = await self.generate_test_cases(feature_description)
        print(f"   ✅ Generated {len(self.test_cases)} test cases")

        reporter = BugReporter(self.session_id)
        report = reporter.generate_report(
            feature_description=feature_description,
            url=url,
            bugs=self.bugs,
            test_cases=self.test_cases,
            exploration_log=self.exploration_log,
        )

        if self.browser:
            await self.browser.close()

        print(f"\n{'='*60}")
        print(f"✅ QA Session Complete — {len(self.bugs)} unique bugs, {len(self.test_cases)} test cases")
        print(f"{'='*60}\n")

        return report
