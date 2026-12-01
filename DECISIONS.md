# Technical Decision Log

This document records the important technical decisions made during the development of the AI-Powered Stock Market and Mutual Fund Research Agent, including the reasons, alternatives considered, and trade-offs.

## 2026-12-01 — Initial Project Scope

**Decision:**

Focus the initial implementation on Indian stock market historical data and mutual fund NAV analysis.

**Reason:**

The project requires retrieving financial information from external sources, selecting appropriate tools, processing the retrieved data, and generating meaningful responses.

Starting with a limited scope will allow us to build and evaluate the core agent workflow before introducing more complex features.

**Initial capabilities:**
- Search mutual fund schemes.
- Retrieve the latest mutual fund NAV.
- Retrieve historical mutual fund NAV.
- Retrieve historical stock prices.

**Deferred capabilities:**
- Real-time stock market streaming.
- Financial news analysis.
- Advanced technical indicators.
- Portfolio analysis and investment recommendations.

## 2026-12-01 — Financial Data Providers

**Decision:**

Use MFapi.in for mutual fund data and Alpha Vantage for stock market data.

**Reason:**

Both providers offer free access suitable for initial prototype development.

- MFapi.in provides mutual fund search and NAV history without requiring an API key.
- Alpha Vantage provides stock market data through a free API key with request limitations.

**Trade-offs and limitations:**
- Alpha Vantage has daily request limits on its free tier.
- Indian stock symbol and endpoint coverage must be verified.
- The initial implementation will focus on historical data rather than real-time market access.

## 2026-12-01 — Initial Technology Stack

**Decision:**

Use Python as the primary development language.

**Technologies under consideration:**
- Python for agent implementation and financial calculations.
- FastAPI for backend API development.
- Pandas and NumPy for financial data processing.
- SQLite for optional persistence.
- LangGraph, LangChain, and CrewAI for agent orchestration.

**Reason:**

Python provides suitable libraries for API integration, data processing, and agent development.

**Status:**

The agent framework has not yet been selected. Framework evaluation will be completed on Wednesday.

## 2026-12-01 — Agent-Based Architecture

**Decision:**

Build an agent that dynamically selects tools based on the user's question instead of implementing a fixed workflow for every query.

**Reason:**

Different financial questions require different data sources and operations. The agent should determine which tools are required, execute them, process their results, and generate a response.

**Initial tools:**
- search_mutual_funds
- get_mutual_fund_nav
- get_stock_history

## Future Decisions

Additional decisions will be recorded here as the project progresses:

- Raw agent loop implementation and observations.
- Agent framework evaluation and final selection.
- Tool integration and execution strategy.
- State management and error handling.
- Evaluation strategy and improvements.

