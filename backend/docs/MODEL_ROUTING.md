# Model routing

Model IDs are configurable in `.env`; verify they are available to your API account before enabling each provider.

| Responsibility | Provider/model default | Why |
|---|---|---|
| Chief orchestrator / tool use | Google `gemini-3.8-flash` | Google positions it for agentic workflows and multi-step execution. |
| High-volume news extraction | DeepSeek `deepseek-flash` | Current DeepSeek API model with JSON and tool-call support. |
| Independent thesis review | Anthropic `claude-sonnet-5-5` | Anthropic lists it as a fast balance of speed and intelligence with tool use. |
| Deterministic calculations | Python | Exact arithmetic, indicators, fee checks and risk validation do not require an LLM. |

The orchestrator must not call an LLM on every tick. Run deterministic market filters continuously; ask models to investigate only candidates that pass the filters. Never allow a model to set its own unrestricted order size or bypass risk checks.

Official references:
- Gemini models: https://ai.google.dev/gemini-api/docs/models
- Gemini function calling SDK: https://googleapis.github.io/python-genai/
- DeepSeek models and pricing: https://api-docs.deepseek.com/quick_start/pricing/
- Anthropic models: https://platform.claude.com/docs/en/models/overview
