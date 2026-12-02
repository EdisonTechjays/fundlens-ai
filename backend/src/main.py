"""FundLens AI command-line entry point.

Usage (from the repository root):
    python backend/src/main.py "What is the latest NAV of HDFC Large Cap Fund?"
    python backend/src/main.py "Find HDFC mutual funds." --save-trace
    python backend/src/main.py            # interactive mode
"""

import argparse
import logging
import sys

from agent.agent_loop import AgentResult, run_agent
from config import load_settings
from services.llm_service import LLMService
from tools.tool_registry import build_default_registry


def ask(question: str, show_trace: bool, save_trace: bool) -> AgentResult:
    settings = load_settings()
    result = run_agent(
        question=question,
        llm=LLMService(settings),
        registry=build_default_registry(settings),
        model_name=settings.openai_model,
        max_iterations=settings.agent_max_iterations,
    )

    print("\n" + result.final_answer + "\n")
    if show_trace:
        print(result.trace.render_text())
    if save_trace:
        path = result.trace.save(settings.trace_dir)
        print(f"Trace saved to {path}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FundLens AI — raw agent loop (Tuesday)")
    parser.add_argument("question", nargs="?", help="Question to ask. Omit for interactive mode.")
    parser.add_argument("--save-trace", action="store_true", help="Save the full trace as JSON.")
    parser.add_argument("--no-trace", action="store_true", help="Do not print the trace.")
    parser.add_argument("--verbose", action="store_true", help="Show INFO log lines.")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.question:
        result = ask(args.question, not args.no_trace, args.save_trace)
        return 0 if result.status == "completed" else 1

    print("FundLens AI — type a question, or 'exit' to quit.")
    while True:
        try:
            question = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if question.lower() in {"exit", "quit"}:
            return 0
        if question:
            ask(question, not args.no_trace, args.save_trace)


if __name__ == "__main__":
    sys.exit(main())
