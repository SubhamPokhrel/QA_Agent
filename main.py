#!/usr/bin/env python3
"""
AI QA Agent - CLI Entry Point
Usage: python main.py --url http://localhost:3000 --feature "Test login feature"
"""

import asyncio
import argparse
import sys
import json
import warnings


def silence_windows_asyncio_warnings():
    """
    On Windows, Playwright uses ProactorEventLoop which emits ResourceWarning
    from __del__ during GC after the event loop closes. This is a known
    CPython/asyncio bug (https://bugs.python.org/issue39232).
    We silence it by patching the __del__ methods directly so they never warn.
    """
    if sys.platform != "win32":
        return
    warnings.filterwarnings("ignore", category=ResourceWarning)
    try:
        import asyncio.proactor_events as pe
        import asyncio.base_subprocess as bs

        def _silent_del_pipe(self):
            try:
                if self._sock is not None:
                    self._sock.close()
            except Exception:
                pass

        def _silent_del_subprocess(self):
            try:
                if self._proc is not None and self._proc.returncode is None:
                    self._proc.kill()
            except Exception:
                pass

        pe._ProactorBasePipeTransport.__del__ = _silent_del_pipe
        bs.BaseSubprocessTransport.__del__    = _silent_del_subprocess
    except Exception:
        pass  # If patching fails, the warnings filter above still helps


def print_banner():
    print("""
╔══════════════════════════════════════════════════════════╗
║           🤖 AI QA AGENT - Autonomous Tester             ║
║      Powered by Ollama (local LLM) + Playwright          ║
╚══════════════════════════════════════════════════════════╝
""")


def print_summary(report: dict):
    summary = report["summary"]
    bugs    = report["bugs"]

    print("\n" + "═" * 60)
    print("📊 QA REPORT SUMMARY")
    print("═" * 60)
    print(f"Feature tested: {report['feature']}")
    print(f"Risk Level: {summary['risk_level']}")
    print()

    if bugs:
        print(f"🐛 Found {len(bugs)} bug(s):\n")
        for bug in bugs:
            icon = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🟢"}.get(
                bug["severity"].lower(), "⚪"
            )
            print(f"  {icon} {bug['id']}: {bug['title']}")
            print(f"     Category: {bug['category']} | Severity: {bug['severity'].upper()}")
            print(f"     {bug['description'][:100]}...")
            print()
    else:
        print("✅ No bugs found!\n")

    print(f"📋 Generated {summary['total_test_cases']} test cases")
    print(f"🔍 Performed {summary['exploration_steps']} exploration steps")
    print("═" * 60)


async def main():
    print_banner()

    parser = argparse.ArgumentParser(description="AI QA Agent - Autonomous Web Tester")
    parser.add_argument("--url",        required=True,  help="URL of the app to test")
    parser.add_argument("--feature",    required=True,  help="Feature description to test")
    parser.add_argument("--model",      default="llama3.2", help="Ollama model (default: llama3.2)")
    parser.add_argument("--headless",   action="store_true",  default=True)
    parser.add_argument("--no-headless", dest="headless", action="store_false", help="Show browser window")
    parser.add_argument("--output",     default=None,   help="Save report to JSON file")
    args = parser.parse_args()

    import httpx
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get("http://localhost:11434/api/tags")
            models = resp.json().get("models", [])
            model_names = [m["name"].split(":")[0] for m in models]
            print(f"✅ Ollama connected | Models: {', '.join(model_names) or 'none'}")
            if args.model.split(":")[0] not in model_names:
                print(f"⚠️  Model '{args.model}' not found.")
                if model_names:
                    args.model = model_names[0]
                    print(f"   Using: {args.model}")
    except Exception:
        print("❌ Cannot connect to Ollama — run: ollama serve")
        sys.exit(1)

    from agent import QAAgent
    agent  = QAAgent(model=args.model, headless=args.headless)
    report = await agent.run(feature_description=args.feature, url=args.url)

    print_summary(report)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"\n💾 Report saved to: {args.output}")


if __name__ == "__main__":
    silence_windows_asyncio_warnings()   # Must be BEFORE asyncio.run()
    asyncio.run(main())
