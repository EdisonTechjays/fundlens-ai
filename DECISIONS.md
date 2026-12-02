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

## 2026-12-02 — Raw Agent Loop (Tuesday)

**Decision:**

Implement the first working agent as a hand-written Python loop, with no agent framework (no LangChain, LangGraph or CrewAI). Claude is reached through the local subAPI gateway using the standard OpenAI Python SDK. Tuesday's scope is limited to two mutual fund tools.

**Reason:**

Building the loop by hand shows exactly which work an agent framework would take over: conversation state, tool schemas, tool dispatch, validation, error handling, iteration limits and tracing. This gives Wednesday's framework comparison concrete material, not just marketing claims.

**LLM integration (subAPI + Claude):**
- `services/llm_service.py` wraps `openai.OpenAI(base_url=OPENAI_BASE_URL, api_key=OPENAI_API_KEY)` and calls `chat.completions.create` with `model=OPENAI_MODEL`, `tools` and `tool_choice="auto"`.
- All settings come from `.env` through `config.py`. Defaults are `http://127.0.0.1:8787/v1`, `local-dev` and `claude`.
- Verified live before building: the gateway is reachable, plain chat works, and tool calling works end-to-end. Claude returns standard `tool_calls`, and it uses `role: "tool"` results on the next turn.
- According to the subAPI README, function calling is an **experimental emulation** using a JSON envelope. **Parameter schemas are not validated by the gateway**, and `strict: true` is rejected. The app therefore validates all arguments itself and does not use `strict`.
- `max_retries=0` is the default (`LLM_MAX_RETRIES`), following subAPI's advice that automatic retries waste subscription allowance.
- Token usage is reported by subAPI and recorded per model call. If it were missing, the trace would show `unavailable`. It is never estimated.

**Tools implemented (MFapi.in, no API key):**
- `search_mutual_funds(query)` calls `GET /mf/search?q=` and returns scheme names and codes, capped at 20 with a `truncated` flag.
- `get_mutual_fund_nav(scheme_code)` calls `GET /mf/{code}/latest` and returns the NAV, NAV date, scheme name and fund house. NAV and date are passed through exactly as the API returns them.
- Errors are returned as structured results (`timeout`, `connection_error`, `http_error`, `not_found`, `unexpected_response`). They are never raised into the loop.
- Tool schemas (`tools/definitions.py`) are separate from the implementations (`tools/mutual_fund_tools.py`). `tools/tool_registry.py` links the two.

**How tool execution and conversation state are managed:**
- Conversation state is a plain Python `messages` list for one request: system prompt, then the user question, then each assistant message (including its `tool_calls`), then one `tool` message per `tool_call_id`.
- Each iteration makes one model call. If the response has tool calls, every call is passed to the registry: check the tool exists, parse the JSON arguments, validate against the schema (required fields, no extra fields, types, non-empty strings, positive integers, digit-string codes converted to int), then execute. The result is serialized back as a `tool` message.
- Tool and validation errors are returned to the model as tool results so it can recover. They do not crash the loop.
- The loop stops when the model replies without tool calls (`completed`), on a model or gateway error (`model_error`), on an empty reply (`empty_response`), or after `AGENT_MAX_ITERATIONS` model calls, which defaults to 5 (`max_iterations_reached`).
- The loop never hardcodes the order of tool calls. The model chooses.
- Every run produces a `RunTrace` containing: run ID, question, model, model and tool call counts, each tool's name, arguments, status, result and latency, model latency and token usage, errors, final answer and status. The CLI prints it, and `--save-trace` writes it as JSON to `traces/`.

**Test results (run on 2026-12-02):**
- 45 deterministic tests (mocked HTTP, scripted fake LLM) passed. They cover the tools, the registry and the agent loop.
- 5 live integration tests against the real subAPI gateway and MFapi.in (`evals/test_cases.json`) passed:
  - "Find HDFC mutual funds" made one search call, and the answer listed the API results.
  - "Latest NAV of HDFC Top 100 Fund" searched for "HDFC Top 100" with no results, searched again for "HDFC Large Cap", then made two NAV calls in one turn using codes 102000 and 119018 from the search. The answer included the NAV and date (01-12-2026) from MFapi.in. This took 4 model calls.
  - "Find HDFC Top 100 Fund and tell me its latest NAV" followed the same multi-step flow and passed.
  - "What is a mutual fund?" made no tool calls.
  - A non-existent fund got one search with empty results, and the agent reported nothing found without inventing a scheme.

**Challenges encountered:**
- **The fund was renamed.** HDFC Top 100 Fund is now HDFC Large Cap Fund, so MFapi search for "HDFC Top 100" returns `[]`. Claude used its own knowledge to try the new name. This works, but it depends on the model's knowledge being correct. The system prompt allows one alternative search but forbids inventing data.
- **MFapi reports unknown scheme codes as success.** It returns HTTP 200 with `status: SUCCESS` and empty `data`. Checking the HTTP status is not enough, so the tool checks for empty `data` and returns `not_found`.
- **Number formatting.** Claude reformats numbers (`1299.18800` becomes `1,299.188`), so grounding checks in the live tests have to normalise values before comparing.
- **The iteration budget is tight.** A rename plus a NAV lookup uses 4 of the 5 iterations (search, search again, NAV, answer). One more step would hit the limit.
- **Latency comes mostly from the model.** Model calls take about 3–14 s each through subAPI, while MFapi calls take about 0.1–0.3 s. A 4-step question takes about 20 s.
- **Prompt tokens grow on every iteration.** The whole history, including large search results, is resent each time.

**Limitations:**
- Command-line interface only. There is no FastAPI endpoint yet, and no memory across requests (each question starts a fresh conversation).
- No retry or backoff for MFapi or model errors. Failures are reported once.
- The argument validator only supports the small JSON-schema subset the tools use.
- Tools run one after another, even when the model requests several in one turn.
- Search results are capped at 20, so broad queries such as "HDFC" show only part of the list.
- Answers about renamed funds depend on the model's own knowledge to pick the alternative search term.
- Historical NAV, stock prices and analysis are out of Tuesday's scope.

**Manual work an agent framework could simplify (input for Wednesday):**
- **Conversation state:** building and appending `messages` by hand, converting assistant `tool_calls` back into OpenAI format, and matching every `tool_call_id` with a `tool` message.
- **Tool schemas:** writing JSON schemas by hand and keeping them in sync with the Python function signatures. Frameworks typically generate these from type hints or docstrings.
- **Tool execution:** looking up tools by name, parsing JSON arguments, validating them (the gateway doesn't), handling unknown tools, and wrapping exceptions.
- **Errors and retries:** deciding which errors go back to the model and which stop the run. Retry and backoff are not implemented yet. Writing them by hand means:
  - deciding which errors are worth retrying (timeouts, 5xx) and which are not (HTTP 400, invalid arguments);
  - backing off between attempts and honouring `Retry-After`;
  - not retrying after a subAPI usage-limit pause (HTTP 429), because retries burn subscription allowance;
  - applying the same policy separately to model calls and to each tool.
- **Streaming:** not implemented. Each answer appears only after the whole loop finishes, which is about 20 s for a multi-step NAV question. Doing it by hand means:
  - reading the response in chunks;
  - putting tool-call arguments back together from those chunks;
  - deciding mid-stream whether the reply is a tool call or a final answer;
  - streaming progress across several loop iterations, not just one model reply.

  subAPI also holds back tool calls until their full JSON arrives, even when streaming, so a tool-calling turn shows nothing until it is complete.
- **Iteration limits:** a custom loop counter and stop reasons. Frameworks provide recursion or step limits.
- **Tracing:** a custom trace object, latency timers, token aggregation and rendering. Frameworks offer callbacks or integrations (e.g. LangSmith).
- **Response handling:** telling tool calls apart from final answers, handling empty content and `finish_reason`, and converting SDK objects into plain data.
- **Testing:** a scripted fake LLM was needed to test the loop deterministically.

## Future Decisions

Additional decisions will be recorded here as the project progresses:

- Raw agent loop implementation and observations.
- Agent framework evaluation and final selection.
- Tool integration and execution strategy.
- State management and error handling.
- Evaluation strategy and improvements.

