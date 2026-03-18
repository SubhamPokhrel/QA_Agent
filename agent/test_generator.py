"""
Test Case Generator
Uses LLM to generate comprehensive test cases for a feature.
"""

import json
import re


# Hardcoded fallback test cases for login/auth — used when LLM parse fails
FALLBACK_TEST_CASES = [
    {
        "name": "Valid login with correct credentials",
        "type": "functional", "priority": "critical",
        "description": "Verify a registered user can log in with correct email and password.",
        "preconditions": ["User account exists"],
        "steps": ["Navigate to /login", "Enter valid email", "Enter correct password", "Click submit"],
        "test_data": {"email": "demo@test.com", "password": "password123"},
        "expected": "User is redirected to dashboard",
        "tags": ["login", "happy-path"],
    },
    {
        "name": "Login fails with wrong password",
        "type": "functional", "priority": "high",
        "description": "Verify login is rejected when password is incorrect.",
        "preconditions": ["User account exists"],
        "steps": ["Navigate to /login", "Enter valid email", "Enter wrong password", "Click submit"],
        "test_data": {"email": "demo@test.com", "password": "wrongpassword"},
        "expected": "Error message shown, user not logged in",
        "tags": ["login", "negative"],
    },
    {
        "name": "SQL injection in email field",
        "type": "security", "priority": "critical",
        "description": "Verify SQL injection in email field does not bypass authentication.",
        "preconditions": [],
        "steps": ["Navigate to /login", "Enter SQL payload in email field", "Submit form"],
        "test_data": {"email": "' OR '1'='1' --", "password": "anything"},
        "expected": "Login rejected, no unauthorized access",
        "tags": ["security", "sql-injection"],
    },
    {
        "name": "XSS in email field",
        "type": "security", "priority": "high",
        "description": "Verify XSS payload in email field is sanitized and not executed.",
        "preconditions": [],
        "steps": ["Navigate to /login", "Enter XSS payload in email", "Submit form"],
        "test_data": {"email": "<script>alert(1)</script>", "password": "test"},
        "expected": "Input sanitized, no script executes",
        "tags": ["security", "xss"],
    },
    {
        "name": "Empty fields submission",
        "type": "edge_case", "priority": "high",
        "description": "Verify form validation rejects empty email and password.",
        "preconditions": [],
        "steps": ["Navigate to /login", "Leave all fields empty", "Click submit"],
        "test_data": {"email": "", "password": ""},
        "expected": "Validation error shown, form not submitted",
        "tags": ["validation", "edge-case"],
    },
    {
        "name": "Rate limiting on failed logins",
        "type": "security", "priority": "high",
        "description": "Verify the login endpoint throttles after multiple failed attempts.",
        "preconditions": [],
        "steps": ["Submit incorrect credentials 10 times in a row", "Check for lockout or delay"],
        "test_data": {"attempts": 10},
        "expected": "Account locked or CAPTCHA shown after 5 failures",
        "tags": ["security", "rate-limiting"],
    },
    {
        "name": "Password reset page accessible",
        "type": "functional", "priority": "high",
        "description": "Verify the forgot-password page loads and accepts email input.",
        "preconditions": [],
        "steps": ["Navigate to /forgot-password", "Enter registered email", "Submit form"],
        "test_data": {"email": "demo@test.com"},
        "expected": "Confirmation message shown, reset email sent",
        "tags": ["password-reset"],
    },
    {
        "name": "Session invalidated after logout",
        "type": "security", "priority": "medium",
        "description": "Verify session token is invalidated server-side after logout.",
        "preconditions": ["User is logged in"],
        "steps": ["Log in", "Copy session cookie", "Click logout", "Reuse session cookie to access /dashboard"],
        "test_data": {},
        "expected": "Session rejected, user redirected to login",
        "tags": ["security", "session"],
    },
    {
        "name": "Generic error message on failed login",
        "type": "security", "priority": "medium",
        "description": "Verify login failure does not reveal whether the email is registered.",
        "preconditions": [],
        "steps": ["Enter non-existent email", "Submit", "Enter existing email with wrong password", "Submit"],
        "test_data": {},
        "expected": "Same generic error in both cases",
        "tags": ["security", "information-disclosure"],
    },
    {
        "name": "CSRF token on login form",
        "type": "security", "priority": "medium",
        "description": "Verify the login form includes a CSRF token.",
        "preconditions": [],
        "steps": ["Inspect login form HTML", "Check for hidden CSRF token field"],
        "test_data": {},
        "expected": "CSRF token present and validated on submit",
        "tags": ["security", "csrf"],
    },
    {
        "name": "Login with 500-character password",
        "type": "edge_case", "priority": "low",
        "description": "Verify the app handles very long password input gracefully.",
        "preconditions": [],
        "steps": ["Enter valid email", "Enter 500-character password string", "Submit"],
        "test_data": {"password": "A" * 500},
        "expected": "Graceful error or rejection, no crash",
        "tags": ["edge-case", "boundary"],
    },
    {
        "name": "Login page accessible via keyboard only",
        "type": "accessibility", "priority": "low",
        "description": "Verify all login form elements are reachable and operable via keyboard.",
        "preconditions": [],
        "steps": ["Open login page", "Tab through all fields and submit button", "Submit using Enter key"],
        "test_data": {},
        "expected": "All elements focusable, form submittable without mouse",
        "tags": ["accessibility", "keyboard"],
    },
]


class TestCaseGenerator:
    def __init__(self, agent):
        self.agent = agent

    async def generate(self, feature_description: str) -> list[dict]:
        """Generate formal test cases, falling back to built-in set if LLM parse fails."""

        # Build prompt with escaped braces so f-string doesn't choke
        schema = (
            '{\n'
            '  "name": "Test case name",\n'
            '  "type": "functional|security|edge_case|accessibility|performance",\n'
            '  "priority": "critical|high|medium|low",\n'
            '  "description": "What this test validates",\n'
            '  "preconditions": ["prerequisite 1"],\n'
            '  "steps": ["step 1", "step 2"],\n'
            '  "test_data": {},\n'
            '  "expected": "Expected outcome",\n'
            '  "tags": ["tag1", "tag2"]\n'
            '}'
        )

        prompt = (
            f"Generate 10 comprehensive test cases for: {feature_description}\n\n"
            "Cover: happy path, wrong credentials, SQL injection, XSS, empty fields, "
            "rate limiting, password reset, session invalidation, CSRF, accessibility.\n\n"
            f"Each test case must follow this schema:\n{schema}\n\n"
            "Return ONLY a valid JSON array of 10 test case objects. "
            "No explanation, no markdown, no code fences."
        )

        response = await self.agent.ask_llm(prompt)
        print(f"   🔎 TestGen LLM ({len(response)} chars): {response[:120].strip()}")

        # Use the agent's robust extractor
        cases = self.agent._extract_json_array(response)

        if len(cases) >= 3:
            print(f"   ✅ LLM generated {len(cases)} test cases")
            return cases

        # LLM failed — use the comprehensive built-in set
        print(f"   ⚠️  LLM returned {len(cases)} cases — using built-in test suite ({len(FALLBACK_TEST_CASES)} cases)")
        return FALLBACK_TEST_CASES
