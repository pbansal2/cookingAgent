# FridgeForge

FridgeForge is a Streamlit MVP that turns pantry ingredients into recipe recommendations with an OpenAI Agents SDK Chef Agent.

## What It Does

- Accepts pantry ingredients from the sidebar or directly in the chat prompt
- Uses a single Chef Agent powered by the OpenAI Agents SDK
- Searches Spoonacular recipes by ingredient overlap
- Returns 3 to 5 recipe options with time, source links, used ingredients, and missing ingredients
- Builds a shopping list from the selected recipe's missing ingredients
- Adds optional Langfuse observations around app requests and tool calls

## Stack

- Streamlit
- OpenAI Agents SDK
- Spoonacular API
- Langfuse
- Pydantic

## Setup

1. Create a virtual environment and install dependencies:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Copy `.env.example` into `.env` and set:

   - `OPENAI_API_KEY`
   - `SPOONACULAR_API_KEY`
   - `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` if you want tracing in Langfuse

3. Start the app:

   ```bash
   streamlit run app.py
   ```

## Project Layout

- `app.py`: Streamlit UI
- `fridgeforge/agent.py`: Chef Agent setup and execution
- `fridgeforge/recipe_api.py`: Spoonacular client and normalization
- `fridgeforge/models.py`: shared schemas for requests and results
- `fridgeforge/observability.py`: optional Langfuse wrappers
- `fridgeforge/persistence.py`: local session persistence for pantry, chat history, and shopping list
- `tests/test_core.py`: focused tests for normalization and shopping-list logic

## Notes

- OpenAI Agents SDK tracing is enabled by default unless you disable it with `OPENAI_AGENTS_DISABLE_TRACING=1`.
- The app is session-scoped today: pantry, chat, and shopping list all live in Streamlit session state.
- Refresh-safe local state is stored in `.fridgeforge_state/` and ignored by Git.
- `.env` and `.streamlit/secrets.toml` are intentionally local-only and should not be committed.
- Live web search is intentionally left out of the MVP. Spoonacular is the primary recipe source for this first version.
