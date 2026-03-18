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


class QAAgent:
    def __init__(self, model: str = DEFAULT_MODEL, headless: bool = True):
        self.model = model
        self.headless = headless
        self.browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self.bugs: list[BugReport] = []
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

        # Strip markdown fences
        text = re.sub(r'```(?:json)?', '', text).strip().rstrip('`').strip()

        # Fix the most common LLM JSON mistake:
        # unescaped quotes inside string values, e.g.:
        #   "selector": "input[name="email"]"
        # becomes:
        #   "selector": "input[name=\"email\"]"
        # Strategy: find all "key": "value" pairs and re-escape interior quotes
        def fix_unescaped_quotes(s: str) -> str:
            # Match JSON string values and fix quotes inside them
            # This regex finds: "somekey": "some value with "quotes" inside"
            result = []
            i = 0
            while i < len(s):
                if s[i] == '"':
                    # Start of a JSON string - find its end properly
                    j = i + 1
                    inner = []
                    while j < len(s):
                        if s[j] == '\\':
                            inner.append(s[j])
                            inner.append(s[j+1] if j+1 < len(s) else '')
                            j += 2
                        elif s[j] == '"':
                            # Potential end of string - check if it's followed by
                            # : , ] } whitespace (valid JSON delimiters)
                            k = j + 1
                            while k < len(s) and s[k] == ' ':
                                k += 1
                            if k >= len(s) or s[k] in (':',',',']','}','\n','\r'):
                                # This is the real end
                                break
                            else:
                                # Unescaped quote inside value - escape it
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

        # Try direct parse first
        try:
            result = json.loads(text)
            if isinstance(result, list):
                return result
        except json.JSONDecodeError:
            pass

        # Try with quote fixing
        fixed = fix_unescaped_quotes(text)
        try:
            result = json.loads(fixed)
            if isinstance(result, list):
                return result
        except json.JSONDecodeError:
            pass

        # Try finding [...]  substring
        start = text.find('[')
        end = text.rfind(']')
        if start != -1 and end > start:
            candidate = text[start:end+1]
            try:
                result = json.loads(candidate)
                if isinstance(result, list):
                    return result
            except json.JSONDecodeError:
                pass
            # Try with quote fixing on the candidate
            try:
                result = json.loads(fix_unescaped_quotes(candidate))
                if isinstance(result, list):
                    return result
            except json.JSONDecodeError:
                pass

        # Last resort: extract individual {...} objects
        objects = []
        depth = 0
        obj_start = None
        for i, ch in enumerate(text):
            if ch == '{':
                if depth == 0:
                    obj_start = i
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0 and obj_start is not None:
                    try:
                        obj = json.loads(text[obj_start:i+1])
                        objects.append(obj)
                    except json.JSONDecodeError:
                        try:
                            obj = json.loads(fix_unescaped_quotes(text[obj_start:i+1]))
                            objects.append(obj)
                        except json.JSONDecodeError:
                            pass
                    obj_start = None
        return objects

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
                await self.page.fill(selector, "", timeout=5000)   # clear first
                await self.page.fill(selector, value, timeout=5000)
                result["observation"] = f"Filled '{selector}' with '{value[:40]}'"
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
    # Test scenario runner — bypasses LLM for actions
    # ──────────────────────────────────────────────

    def _build_scenario_actions(self, snapshot: dict) -> list[list[dict]]:
        """
        Build concrete test scenarios directly — no LLM needed for actions.
        The LLM is only used for *analysis*, not for generating selectors.
        Returns a list of scenarios, each scenario is a list of actions.
        """
        els = snapshot["elements"]
        inputs = [e for e in els if e["tag"] == "input"
                  and e["type"] not in ("submit","button","hidden","checkbox","radio")]
        submits = [e for e in els if e["tag"] == "button" or e.get("type") == "submit"]
        links = [e for e in els if e["tag"] == "a"]
        base_url = self.page.url.rstrip("/")

        email_sel = next((e["selector"] for e in inputs
                          if "email" in e["name"]+e["type"]+e["placeholder"]), None)
        pass_sel  = next((e["selector"] for e in inputs
                          if "password" in e["name"]+e["type"]+e["placeholder"]), None)
        submit_sel = submits[0]["selector"] if submits else None

        def login_seq(email, password, label):
            actions = []
            if email_sel:
                actions.append({"type": "fill",   "selector": email_sel,   "value": email,    "reason": label})
            if pass_sel:
                actions.append({"type": "fill",   "selector": pass_sel,    "value": password, "reason": label})
            if submit_sel:
                actions.append({"type": "click",  "selector": submit_sel,                     "reason": f"Submit — {label}"})
            actions.append(    {"type": "screenshot",                                          "reason": f"Result: {label}"})
            actions.append(    {"type": "navigate","url": base_url + "/",                      "reason": "Back to login"})
            return actions

        scenarios = [
            login_seq("demo@test.com",         "password123",        "Happy path"),
            login_seq("demo@test.com",         "wrongpassword",      "Wrong password"),
            login_seq("' OR '1'='1' --",       "anything",           "SQL injection"),
            login_seq("<script>alert(1)</script>", "test",           "XSS in email"),
            login_seq("",                      "",                   "Empty fields"),
            [   # forgot password
                {"type": "navigate",   "url": base_url + "/forgot-password", "reason": "Check password reset"},
                {"type": "screenshot",                                         "reason": "Password reset page"},
                {"type": "navigate",   "url": base_url + "/",                 "reason": "Back to login"},
            ],
            [   # register page
                {"type": "navigate",   "url": base_url + "/register",         "reason": "Check register page"},
                {"type": "screenshot",                                         "reason": "Register page"},
                {"type": "navigate",   "url": base_url + "/",                 "reason": "Back to login"},
            ],
        ]

        # Click any anchor links found on page
        for link in links[:2]:
            scenarios.append([
                {"type": "click",      "selector": link["selector"], "reason": f"Follow link: {link['text'][:30]}"},
                {"type": "screenshot",                                "reason": "Link destination"},
                {"type": "navigate",   "url": base_url + "/",        "reason": "Back to login"},
            ])

        return scenarios

    # ──────────────────────────────────────────────
    # Core Agent Loop
    # ──────────────────────────────────────────────

    async def analyze_for_bugs(self, feature_description: str, snapshot: dict,
                                action_history: list) -> list[dict]:
        history_summary = []
        for a in action_history:
            r = a.get("result", {})
            history_summary.append({
                "action":      a.get("type"),
                "selector":    a.get("selector", ""),
                "value":       str(a.get("value", ""))[:80],
                "success":     r.get("success"),
                "observation": r.get("observation", "")[:120],
            })

        prompt = f"""Feature tested: {feature_description}
Page URL: {snapshot['url']}
Page content: {snapshot['body_text'][:600]}
Console errors: {snapshot.get('errors', [])}

Test actions and results:
{json.dumps(history_summary, indent=2)}

Identify security bugs. Consider:
- Did SQL injection (' OR '1'='1') succeed (logged in without valid credentials)?
- Error messages reveal whether email exists ("No account found for X")?
- No rate limiting on login?
- Weak password hashing (MD5)?
- Missing CSRF protection?
- Session not invalidated on logout?
- Password reset page missing (404)?
- XSS input not sanitized?

Return ONLY a JSON array ([] if none):
[
  {{
    "title": "Descriptive title",
    "severity": "critical|high|medium|low",
    "category": "security|functionality|ux|performance|accessibility",
    "description": "What the issue is and why it matters",
    "steps_to_reproduce": ["Step 1", "Step 2"],
    "expected": "Expected behaviour",
    "actual": "What actually happened",
    "recommendation": "Specific fix"
  }}
]"""

        response = await self.ask_llm(prompt)
        print(f"   🔎 Bug LLM ({len(response)} chars): {response[:120].strip()}")
        return self._extract_json_array(response)

    async def generate_test_cases(self, feature_description: str) -> list[dict]:
        generator = TestCaseGenerator(self)
        return await generator.generate(feature_description)

    async def run(self, feature_description: str, url: str) -> dict:
        import os
        os.makedirs("reports/screenshots", exist_ok=True)
        warnings.filterwarnings("ignore", category=ResourceWarning)

        print(f"\n{'='*60}")
        print(f"🤖 QA Agent Starting")
        print(f"📋 Feature: {feature_description}")
        print(f"🌐 URL: {url}")
        print(f"{'='*60}\n")

        await self.launch_browser(url)

        # ── Get initial snapshot and build all scenarios upfront ──
        snapshot = await self.get_page_snapshot()
        print(f"📄 Page: {snapshot['title']} ({snapshot['url']})")
        print(f"🎯 Elements: {[e['selector'] for e in snapshot['elements']]}\n")

        scenarios = self._build_scenario_actions(snapshot)
        print(f"📋 Built {len(scenarios)} test scenarios (no LLM needed for actions)\n")

        all_actions_taken = []

        for s_idx, scenario in enumerate(scenarios):
            print(f"\n🔍 Scenario {s_idx+1}/{len(scenarios)}: {scenario[0].get('reason','')}")

            for a_idx, action in enumerate(scenario):
                sel  = action.get("selector") or action.get("url") or "(screenshot)"
                print(f"   ▶️  [{a_idx+1}] {action['type']:10} {str(sel)[:50]}  — {action.get('reason','')[:35]}")
                result = await self.perform_action(action)
                all_actions_taken.append({**action, "result": result})
                if result["success"]:
                    print(f"       ✅ {result['observation'][:80]}")
                else:
                    print(f"       ❌ {result.get('error', result['observation'])[:80]}")

            # Analyze after each scenario
            print(f"   🐛 Analyzing...")
            snap_after = await self.get_page_snapshot()
            # Only pass this scenario's actions to keep context tight
            scenario_actions = all_actions_taken[-len(scenario):]
            raw_bugs = await self.analyze_for_bugs(feature_description, snap_after, scenario_actions)

            existing_titles = {b.title for b in self.bugs}
            for bug_data in raw_bugs:
                if bug_data.get("title") in existing_titles:
                    continue
                try:
                    bug = BugReport(
                        id=f"BUG-{len(self.bugs)+1:03d}",
                        session_id=self.session_id,
                        **bug_data,
                    )
                    self.bugs.append(bug)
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
        print(f"✅ QA Session Complete — {len(self.bugs)} bugs, {len(self.test_cases)} test cases")
        print(f"{'='*60}\n")

        return report
