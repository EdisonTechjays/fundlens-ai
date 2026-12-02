# AI-Powered Stock Market and Mutual Fund Research Agent

## 1. Problem Statement

### Overview

Investors and financial researchers often need to collect information from multiple sources to understand stock market performance and mutual fund performance. Retrieving financial data, comparing historical performance, and calculating investment metrics manually can be time-consuming.

The goal of this project is to build an AI-powered research agent that accepts natural-language questions, identifies the required financial information, selects the appropriate tools, retrieves data from external APIs, performs calculations, and generates an evidence-based response.

The agent will initially focus on Indian stocks and mutual funds.

### Target Users

- Individual investors researching stocks and mutual funds.
- Financial researchers comparing historical investment performance.
- Users who want to retrieve and understand financial data through natural-language questions.

### Core Capabilities

**Stock Market Analysis**
- Retrieve historical stock prices.
- Summarize historical price movements.
- Calculate basic performance metrics.
- Support technical indicators such as SMA, EMA, and RSI in a later iteration.

**Mutual Fund Analysis**
- Search for mutual fund schemes.
- Retrieve the latest available NAV.
- Retrieve historical NAV data.
- Calculate historical returns.
- Compare the historical performance of multiple mutual funds.

**Investment Research**
- Understand natural-language financial questions.
- Identify the required information and tools.
- Retrieve information from external APIs.
- Perform calculations using Python.
- Generate responses based on retrieved data.
- Identify unavailable data instead of inventing values.

### Initial Project Scope — Week 1

The first implementation will focus on three capabilities:

1. Search for Indian mutual fund schemes.
2. Retrieve the latest and historical NAV of mutual funds.
3. Retrieve historical stock prices.

Advanced technical indicators, financial news analysis, portfolio analysis, real-time streaming, and additional risk metrics can be introduced in later iterations.

## 2. Why an Agent Instead of a Single LLM Call?

A single LLM call is not sufficient for this problem because financial analysis requires retrieving current or historical information from external data providers and performing calculations using actual data.

An AI agent can understand the user's question, determine which information is required, select the appropriate API tools, execute multiple tool calls when necessary, process the returned results, and generate a final response. For example, when a user requests a comparison of two mutual funds, the agent can search for both schemes, retrieve their NAV histories, calculate their historical returns, and present the comparison.

This makes an agent-based approach more suitable than a single LLM call because the workflow requires dynamic tool selection, external data retrieval, and multiple execution steps.

## 3. Example User Inputs and Expected Behaviour

### Example 1: Search Mutual Funds

**User Input:**

Find HDFC mutual fund schemes.

**Expected Behaviour:**
- Identify that the user wants to search for mutual fund schemes.
- Select the `search_mutual_funds` tool.
- Call the mutual fund search API.
- Return matching schemes with their scheme names and scheme codes.

### Example 2: Retrieve Latest NAV

**User Input:**

What is the latest NAV of HDFC Top 100 Fund?

**Expected Behaviour:**
- Identify the mutual fund scheme.
- Search for the scheme if its scheme code is not available.
- Select the `get_mutual_fund_nav` tool.
- Retrieve the latest available NAV.
- Return the NAV along with its date.

### Example 3: Retrieve Historical NAV

**User Input:**

Show me the historical NAV of HDFC Top 100 Fund for the last year.

**Expected Behaviour:**
- Identify the mutual fund scheme.
- Retrieve its historical NAV data for the requested period.
- Summarize the historical NAV movement.
- Include the relevant dates and retrieved data.

### Example 4: Retrieve Stock History

**User Input:**

Show me the historical stock prices of Reliance Industries for the last six months.

**Expected Behaviour:**
- Identify the stock and requested period.
- Select the `get_stock_history` tool.
- Retrieve historical stock price data from the configured provider.
- Summarize the historical price movement.
- Clearly identify the data source and available date range.

### Example 5: Compare Mutual Funds

**User Input:**

Compare the historical performance of HDFC Top 100 Fund and SBI Bluechip Fund over the last year.

**Expected Behaviour:**
- Identify both mutual fund schemes.
- Retrieve the historical NAV data for both schemes.
- Calculate their returns over a comparable period.
- Compare the calculated performance.
- Present the results in a structured format.
- Mention any missing data or limitations.

## 4. External API Integrations

The initial implementation will use the following data providers.

| Provider | Purpose | Authentication |
|---|---|---|
| MFapi.in | Mutual fund search and NAV history | No API key required |
| Alpha Vantage | Historical stock market data | Free API key |

### MFapi.in

Base URL: `https://api.mfapi.in`

Endpoints:

- `GET /mf/search?q={query}` — Search mutual fund schemes.
- `GET /mf/{scheme_code}/latest` — Retrieve the latest NAV.
- `GET /mf/{scheme_code}` — Retrieve historical NAV data.

Documentation: https://www.mfapi.in/docs/

### Alpha Vantage

Website: https://www.alphavantage.co/

Purpose:
- Retrieve historical stock prices.
- Access supported stock market data endpoints.

A free API key is required. The free tier has request limits, so API calls should be used carefully.

Note: Verify Indian stock symbol coverage and endpoint availability before relying on this provider. The initial implementation will use historical data rather than claiming real-time market access.

## 5. Initial Agent Tools

The initial agent will expose the following tools:

| Tool | Description |
|---|---|
| `search_mutual_funds` | Searches for mutual fund schemes using a query |
| `get_mutual_fund_nav` | Retrieves the latest or historical NAV for a scheme |
| `get_stock_history` | Retrieves historical stock prices for a stock and date range |

The agent should decide which tool to use based on the user's question rather than relying on a predefined workflow for every query.

## 6. Definition of Done

The initial version will be considered successful when:

- The agent can accept natural-language financial questions.
- The agent can identify the required information.
- The agent can select and execute the appropriate tools.
- The external APIs return usable financial data.
- The agent can process tool results and generate a grounded response.
- The agent can execute multiple tool calls when required.
- The agent does not fabricate financial data when information is unavailable.
- Each execution provides a trace of model calls, tool calls, and tool results.

## 7. Limitations and Assumptions

- The initial implementation focuses on Indian stocks and mutual funds.
- Historical and end-of-day data will be used where available.
- Real-time market data is not part of the initial scope.
- Free API providers may impose request limits or data usage restrictions.
- Financial calculations will be performed using Python rather than relying on the LLM for numerical accuracy.
- The application is intended for financial research and educational purposes, not automated trading or personalized investment advice.

## 8. Initial Technology Considerations

The following technologies are candidates for the implementation:

- **Language:** Python
- **Backend:** FastAPI
- **Agent Framework:** To be evaluated and selected during Week 1
- **LLM:** To be configured through environment variables
- **Financial Data:** MFapi.in and Alpha Vantage
- **Data Processing:** Pandas and NumPy
- **Storage:** SQLite, if persistence is needed
- **Evaluation:** Python-based evaluation runner

The agent framework will be selected after evaluating suitable options based on tool integration, execution control, state management, and implementation complexity.

## 9. Setup and Run (Tuesday — Raw Agent Loop)

The current implementation is a framework-free agent loop with two mutual fund tools (`search_mutual_funds`, `get_mutual_fund_nav`). See `DECISIONS.md` (2026-12-02) for details.

### Prerequisites

- Python 3.11+
- The subAPI gateway (separate project) running locally. It exposes Claude through an OpenAI-compatible API at `http://127.0.0.1:8787/v1`. Start it from its own directory:

  ```bash
  npm run doctor   # optional: checks that the Claude CLI is installed and logged in
  npm start
  ```

### Install

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # adjust OPENAI_BASE_URL / OPENAI_MODEL if needed
```

### Run

```bash
.venv/bin/python backend/src/main.py "What is the latest NAV of HDFC Large Cap Fund?"
.venv/bin/python backend/src/main.py "Find HDFC mutual funds." --save-trace   # trace JSON in traces/
.venv/bin/python backend/src/main.py                                         # interactive mode
```

Each run prints the answer followed by an execution trace (model calls, tool calls, arguments, results, latency, token usage).

### Test

```bash
.venv/bin/python -m pytest              # deterministic tests (mocked APIs, no network)
.venv/bin/python -m pytest -m live -v   # live tests: needs subAPI running + internet
```

Live test scenarios are defined in `evals/test_cases.json`.
