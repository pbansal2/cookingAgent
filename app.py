from __future__ import annotations

import uuid

import streamlit as st

from fridgeforge.agent import ChefAgentError, run_chef_agent
from fridgeforge.config import AppConfig
from fridgeforge.models import CookRequest, RecipeFilters, RecipeRecommendation
from fridgeforge.persistence import load_state, save_state
from fridgeforge.recipe_api import RecipeSearchError, SpoonacularClient
from fridgeforge.utils import (
    build_shopping_list,
    display_ingredient,
    extract_ingredients_from_prompt,
    format_minutes,
    parse_ingredient_text,
)


st.set_page_config(
    page_title="FridgeForge",
    page_icon="🍳",
    layout="wide",
    initial_sidebar_state="expanded",
)


def inject_styles() -> None:
    """Apply a warm editorial look to the app."""

    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Fraunces:wght@500;600;700&family=Manrope:wght@400;500;600;700&display=swap');

        .stApp {
            background:
                radial-gradient(circle at top left, rgba(230, 158, 91, 0.22), transparent 32%),
                radial-gradient(circle at top right, rgba(191, 90, 42, 0.16), transparent 28%),
                linear-gradient(180deg, #fbf6ef 0%, #f5ede1 100%);
            color: #2b1d16;
            font-family: 'Manrope', sans-serif;
        }

        [data-testid="stSidebar"] {
            background: linear-gradient(180deg, #fff8f0 0%, #f1e0ce 100%);
            border-right: 1px solid rgba(191, 90, 42, 0.14);
        }

        h1, h2, h3 {
            font-family: 'Fraunces', serif !important;
            color: #331e16;
            letter-spacing: -0.02em;
        }

        .hero-shell {
            padding: 1.4rem 1.6rem;
            border-radius: 22px;
            background: linear-gradient(135deg, rgba(255, 247, 236, 0.92), rgba(244, 224, 199, 0.76));
            border: 1px solid rgba(191, 90, 42, 0.16);
            box-shadow: 0 20px 50px rgba(68, 37, 22, 0.08);
            margin-bottom: 1rem;
        }

        .hero-kicker {
            font-size: 0.78rem;
            font-weight: 700;
            letter-spacing: 0.16em;
            text-transform: uppercase;
            color: #bf5a2a;
            margin-bottom: 0.35rem;
        }

        .status-chip {
            display: inline-block;
            margin: 0 0.45rem 0.45rem 0;
            padding: 0.35rem 0.7rem;
            border-radius: 999px;
            background: rgba(191, 90, 42, 0.08);
            color: #7f3915;
            font-size: 0.88rem;
            font-weight: 600;
        }

        .recipe-card {
            border-radius: 22px;
            padding: 1.1rem 1.1rem 0.8rem 1.1rem;
            background: rgba(255, 251, 245, 0.96);
            border: 1px solid rgba(191, 90, 42, 0.15);
            box-shadow: 0 18px 40px rgba(92, 49, 28, 0.08);
            margin-bottom: 1rem;
        }

        .recipe-meta {
            font-size: 0.9rem;
            color: #7e5a43;
            margin-bottom: 0.65rem;
        }

        .ingredient-pill {
            display: inline-block;
            margin: 0 0.35rem 0.35rem 0;
            padding: 0.3rem 0.65rem;
            border-radius: 999px;
            font-size: 0.84rem;
            font-weight: 600;
        }

        .ingredient-pill.have {
            background: rgba(89, 155, 97, 0.13);
            color: #225c2d;
        }

        .ingredient-pill.need {
            background: rgba(191, 90, 42, 0.12);
            color: #8d3610;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def initialize_state() -> None:
    """Seed Streamlit session state."""

    session_id = get_or_create_session_id()
    persisted_state = load_state(session_id)

    st.session_state.setdefault("session_id", session_id)
    st.session_state.setdefault("pantry", persisted_state.get("pantry", []))
    st.session_state.setdefault("chat_history", persisted_state.get("chat_history", []))
    st.session_state.setdefault("shopping_list", persisted_state.get("shopping_list", []))


def get_or_create_session_id() -> str:
    """Keep a stable session id in the URL so refreshes reload the same local state."""

    existing = st.query_params.get("ff_session")
    if isinstance(existing, list):
        existing = existing[0] if existing else None
    if existing:
        return str(existing)

    session_id = uuid.uuid4().hex
    st.query_params["ff_session"] = session_id
    return session_id


def persist_session_state() -> None:
    """Save the current Streamlit session state to disk."""

    save_state(
        st.session_state.session_id,
        {
            "pantry": st.session_state.pantry,
            "chat_history": st.session_state.chat_history,
            "shopping_list": st.session_state.shopping_list,
        },
    )


def add_pantry_items(raw_input: str) -> None:
    """Merge pantry additions into session state."""

    new_items = parse_ingredient_text(raw_input)
    pantry = parse_ingredient_text([*st.session_state.pantry, *new_items])
    st.session_state.pantry = pantry
    persist_session_state()


def remove_pantry_item(item: str) -> None:
    """Remove a pantry item from the active session."""

    st.session_state.pantry = [entry for entry in st.session_state.pantry if entry != item]
    persist_session_state()


def build_filters() -> RecipeFilters:
    """Create normalized filter state from the sidebar controls."""

    diet = st.sidebar.selectbox(
        "Diet",
        options=["any", "vegetarian", "vegan", "gluten free", "dairy free"],
        index=0,
    )
    max_ready_minutes = st.sidebar.number_input(
        "Max total time (minutes)",
        min_value=0,
        max_value=300,
        value=30,
        step=5,
        help="Set to 0 if you do not want a time filter.",
    )
    cuisine = st.sidebar.text_input("Cuisine", placeholder="italian, mexican, indian...")
    exclude_raw = st.sidebar.text_input(
        "Exclude ingredients",
        placeholder="mushrooms, peanuts, anchovies",
    )

    return RecipeFilters(
        max_ready_minutes=max_ready_minutes or None,
        diet=diet,
        cuisine=cuisine.strip() or None,
        exclude_ingredients=parse_ingredient_text(exclude_raw),
        limit=5,
    )


def render_sidebar(config: AppConfig) -> RecipeFilters:
    """Render pantry controls, filters, and shopping list."""

    st.sidebar.title("Kitchen Controls")
    status_bits = [
        "OpenAI ready" if config.has_openai else "OpenAI key missing",
        "Spoonacular ready" if config.has_spoonacular else "Spoonacular key missing",
        "Langfuse on" if config.langfuse_enabled else "Langfuse optional",
    ]
    st.sidebar.caption(" | ".join(status_bits))

    with st.sidebar.form("pantry-add-form", clear_on_submit=True):
        pantry_input = st.text_area(
            "Add pantry ingredients",
            placeholder="eggs, tomatoes, rice, spinach",
            height=80,
        )
        add_clicked = st.form_submit_button("Add To Pantry", use_container_width=True)
    if add_clicked:
        add_pantry_items(pantry_input)

    st.sidebar.markdown("### Pantry")
    if st.session_state.pantry:
        for ingredient in list(st.session_state.pantry):
            label_col, remove_col = st.sidebar.columns([4, 1])
            label_col.write(display_ingredient(ingredient))
            if remove_col.button("x", key=f"remove-{ingredient}", use_container_width=True):
                remove_pantry_item(ingredient)
                st.rerun()
    else:
        st.sidebar.info("Your pantry is empty. You can still type ingredients directly in chat.")

    st.sidebar.markdown("### Filters")
    filters = build_filters()

    st.sidebar.markdown("### Shopping List")
    shopping_list: list[dict[str, object]] = st.session_state.shopping_list
    if shopping_list:
        for index, item in enumerate(shopping_list):
            checked = st.sidebar.checkbox(
                display_ingredient(str(item["name"])),
                value=bool(item["checked"]),
                key=f"shopping-{index}",
            )
            item["checked"] = checked
        persist_session_state()
        if st.sidebar.button("Clear Shopping List", use_container_width=True):
            st.session_state.shopping_list = []
            persist_session_state()
            st.rerun()
    else:
        st.sidebar.caption("Pick a recipe card and add its missing ingredients here.")

    return filters


def render_header(config: AppConfig) -> None:
    """Render the title and product framing."""

    spoonacular_status = "Live API search" if config.has_spoonacular else "Needs Spoonacular key"
    langfuse_status = "Langfuse tracing on" if config.langfuse_enabled else "Langfuse optional"
    st.markdown(
        f"""
        <div class="hero-shell">
            <div class="hero-kicker">FridgeForge</div>
            <h1 style="margin-bottom: 0.35rem;">Turn a random pantry into tonight's dinner.</h1>
            <p style="font-size: 1.02rem; margin-bottom: 0.85rem; color: #5f4638;">
                Your AI Chef Agent looks at what you have at home, searches for recipe matches,
                and gives you a short list of dinner ideas with time, source links, and what you still need.
            </p>
            <span class="status-chip">{spoonacular_status}</span>
            <span class="status-chip">{langfuse_status}</span>
            <span class="status-chip">OpenAI Agents SDK</span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_recipe_card(recipe: RecipeRecommendation, *, index: int) -> None:
    """Render one recipe option with shopping-list controls."""

    with st.container():
        st.markdown('<div class="recipe-card">', unsafe_allow_html=True)
        title_col, time_col = st.columns([5, 1.5])
        title_col.subheader(recipe.title)
        time_col.markdown(f"**{format_minutes(recipe.ready_in_minutes)}**")

        st.markdown(
            f'<div class="recipe-meta">Source: <a href="{recipe.source_url}" target="_blank">{recipe.source_name}</a>'
            + (f" · Serves {recipe.servings}" if recipe.servings else "")
            + "</div>",
            unsafe_allow_html=True,
        )

        if recipe.image_url:
            st.image(recipe.image_url, use_column_width=True)

        st.write(recipe.summary)

        if recipe.used_ingredients:
            st.caption("Uses from your kitchen")
            st.markdown(
                "".join(
                    f'<span class="ingredient-pill have">{display_ingredient(item)}</span>'
                    for item in recipe.used_ingredients
                ),
                unsafe_allow_html=True,
            )

        if recipe.missing_ingredients:
            st.caption("Missing ingredients")
            st.markdown(
                "".join(
                    f'<span class="ingredient-pill need">{display_ingredient(item)}</span>'
                    for item in recipe.missing_ingredients
                ),
                unsafe_allow_html=True,
            )
        else:
            st.success("You already have everything needed for this one.")

        if st.button("Add Missing Ingredients To Shopping List", key=f"shop-{index}", use_container_width=True):
            st.session_state.shopping_list = [
                item.model_dump(mode="json") for item in build_shopping_list(recipe)
            ]
            persist_session_state()
            st.rerun()

        st.markdown("</div>", unsafe_allow_html=True)


def render_message(message: dict[str, object], *, index: int) -> None:
    """Render one chat message plus any attached recipe cards."""

    role = str(message["role"])
    with st.chat_message(role):
        st.markdown(str(message["content"]))
        recipes = message.get("recipes") or []
        for recipe_index, recipe_payload in enumerate(recipes):
            recipe = RecipeRecommendation.model_validate(recipe_payload)
            render_recipe_card(recipe, index=(index * 100) + recipe_index)


def append_assistant_message(content: str, recipes: list[RecipeRecommendation]) -> None:
    """Store agent output inside the session history."""

    st.session_state.chat_history.append(
        {
            "role": "assistant",
            "content": content,
            "recipes": [recipe.model_dump(mode="json") for recipe in recipes],
        }
    )
    persist_session_state()


def main() -> None:
    inject_styles()
    initialize_state()

    config = AppConfig.from_env()
    filters = render_sidebar(config)
    render_header(config)

    if not config.has_openai:
        st.warning("Add `OPENAI_API_KEY` to run the Chef Agent.")
    if not config.has_spoonacular:
        st.warning("Add `SPOONACULAR_API_KEY` to search live recipe data.")

    recipe_client = SpoonacularClient(config.spoonacular_api_key)

    for index, message in enumerate(st.session_state.chat_history):
        render_message(message, index=index)

    prompt = st.chat_input("Ask FridgeForge what you can cook from what you have at home.")
    if not prompt:
        return

    st.session_state.chat_history.append({"role": "user", "content": prompt})
    persist_session_state()
    with st.chat_message("user"):
        st.markdown(prompt)

    request = CookRequest(
        pantry=parse_ingredient_text([*st.session_state.pantry, *extract_ingredients_from_prompt(prompt)]),
        user_prompt=prompt,
        filters=filters,
    )

    with st.chat_message("assistant"):
        with st.spinner("Checking your pantry and searching for strong recipe matches..."):
            try:
                response = run_chef_agent(
                    config=config,
                    request=request,
                    recipe_client=recipe_client,
                    session_id=st.session_state.session_id,
                    chat_history=st.session_state.chat_history[:-1],
                )
            except RecipeSearchError as exc:
                response_text = (
                    "I couldn't complete the live recipe search. "
                    f"{exc} Try checking your API settings or loosening the filters."
                )
                st.error(response_text)
                append_assistant_message(response_text, [])
            except ChefAgentError as exc:
                response_text = f"I hit an agent error while preparing ideas: {exc}"
                st.error(response_text)
                append_assistant_message(response_text, [])
            else:
                st.markdown(response.message)
                for recipe_index, recipe in enumerate(response.recipes):
                    render_recipe_card(recipe, index=recipe_index)
                append_assistant_message(response.message, response.recipes)


if __name__ == "__main__":
    main()
