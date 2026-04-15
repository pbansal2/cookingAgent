from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

from agents import Agent, ModelSettings, RunConfig, Runner, function_tool
from agents.tracing import flush_traces

from fridgeforge.config import AppConfig
from fridgeforge.models import ChefResponse, CookRequest, RecipeCandidate, RecipeFilters, RecipeRecommendation
from fridgeforge.observability import flush_langfuse, observe
from fridgeforge.recipe_api import RecipeSearchError, SpoonacularClient, calculate_total_recipe_minutes
from fridgeforge.utils import build_match_summary, compress_chat_history, parse_ingredient_text


class ChefAgentError(RuntimeError):
    """Raised when the Chef Agent cannot complete the request."""


def _build_input_text(
    request: CookRequest,
    *,
    chat_history: Sequence[dict[str, object]],
) -> str:
    pantry_text = ", ".join(request.pantry) or "No pantry ingredients provided."
    filter_lines = [
        f"- max ready minutes: {request.filters.max_ready_minutes or 'none'}",
        f"- diet: {request.filters.diet}",
        f"- cuisine: {request.filters.cuisine or 'none'}",
        f"- exclude ingredients: {', '.join(request.filters.exclude_ingredients) or 'none'}",
        f"- recipe limit: {request.filters.limit}",
    ]
    history_text = compress_chat_history(chat_history) or "No prior conversation."

    return (
        "You are handling a FridgeForge recipe request.\n"
        f"Pantry ingredients: {pantry_text}\n"
        f"User request: {request.user_prompt}\n"
        "Sidebar filters:\n"
        f"{chr(10).join(filter_lines)}\n"
        "Recent conversation:\n"
        f"{history_text}\n"
        "Use the pantry ingredients when searching, but you may also infer ingredients that the user mentioned in the request."
    )


def create_chef_agent(*, recipe_client: SpoonacularClient, model_name: str) -> Agent:
    """Create the main FridgeForge Chef Agent with local function tools."""

    search_cache: dict[str, list[RecipeCandidate]] = {}

    @function_tool
    def search_recipes_by_ingredients(
        ingredients: list[str],
        max_ready_minutes: int | None = None,
        diet: str = "any",
        cuisine: str | None = None,
        exclude_ingredients: list[str] | None = None,
        limit: int = 5,
    ) -> str:
        """Search Spoonacular for recipes that use the user's available ingredients.

        Args:
            ingredients: Pantry ingredients or ingredients inferred from the user's request.
            max_ready_minutes: Upper bound for total recipe time if the user requested one.
            diet: Dietary preference such as any, vegetarian, vegan, gluten free, or dairy free.
            cuisine: Optional cuisine family such as italian, mexican, or indian.
            exclude_ingredients: Ingredients that should not appear in the recipe.
            limit: Maximum number of recipe ideas to bring back.
        """

        filters = RecipeFilters(
            max_ready_minutes=max_ready_minutes,
            diet=diet,  # type: ignore[arg-type]
            cuisine=cuisine,
            exclude_ingredients=parse_ingredient_text(exclude_ingredients or []),
            limit=limit,
        )

        with observe(
            name="search_recipes_by_ingredients",
            input_payload={"ingredients": ingredients, "filters": filters.model_dump()},
            metadata={"tool": "search_recipes_by_ingredients"},
        ) as observation:
            recipes = recipe_client.search_recipes_by_ingredients(
                ingredients=parse_ingredient_text(ingredients),
                filters=filters,
            )
            search_result_id = uuid.uuid4().hex[:10]
            search_cache[search_result_id] = recipes

            payload = {
                "search_result_id": search_result_id,
                "recipes": [
                    {
                        "title": recipe.title,
                        "ready_in_minutes": recipe.ready_in_minutes,
                        "used_ingredients": recipe.used_ingredients,
                        "missing_ingredients": recipe.missing_ingredients,
                        "source_url": recipe.source_url,
                    }
                    for recipe in recipes
                ],
            }
            if observation is not None:
                observation.update(output={"recipe_count": len(recipes)})
            return json.dumps(payload, indent=2)

    @function_tool
    def calculate_total_time(
        prep_minutes: int | None = None,
        cook_minutes: int | None = None,
        ready_in_minutes: int | None = None,
    ) -> int | None:
        """Calculate a recipe's total time from prep, cook, or ready time values.

        Args:
            prep_minutes: Preparation time in minutes.
            cook_minutes: Cooking time in minutes.
            ready_in_minutes: Total ready time if it is already known.
        """

        return calculate_total_recipe_minutes(
            prep_minutes=prep_minutes,
            cook_minutes=cook_minutes,
            ready_in_minutes=ready_in_minutes,
        )

    @function_tool
    def format_recipe_options(
        search_result_id: str,
        pantry_ingredients: list[str],
    ) -> str:
        """Format cached search results into recommendation objects with short match summaries.

        Args:
            search_result_id: The ID returned by search_recipes_by_ingredients.
            pantry_ingredients: The user's normalized pantry ingredient list.
        """

        recipes = search_cache.get(search_result_id, [])
        recommendations = [
            RecipeRecommendation(
                title=recipe.title,
                source_url=recipe.source_url,
                source_name=recipe.source_name,
                image_url=recipe.image_url,
                ready_in_minutes=recipe.ready_in_minutes,
                servings=recipe.servings,
                used_ingredients=recipe.used_ingredients,
                missing_ingredients=recipe.missing_ingredients,
                summary=build_match_summary(
                    title=recipe.title,
                    used_ingredients=recipe.used_ingredients or pantry_ingredients,
                    missing_ingredients=recipe.missing_ingredients,
                    ready_in_minutes=recipe.ready_in_minutes,
                ),
            )
            for recipe in recipes
        ]

        with observe(
            name="format_recipe_options",
            input_payload={"search_result_id": search_result_id},
            metadata={"tool": "format_recipe_options"},
        ) as observation:
            if observation is not None:
                observation.update(output={"recipe_count": len(recommendations)})
            return json.dumps(
                [recommendation.model_dump(mode="json") for recommendation in recommendations],
                indent=2,
            )

    return Agent(
        name="FridgeForge Chef Agent",
        model=model_name,
        instructions=(
            "You are FridgeForge, a practical AI kitchen assistant. "
            "Always search for recipe options before answering. "
            "After searching, always call format_recipe_options and use that formatted output as the source of truth. "
            "Recommend 3 to 5 recipe options when available. "
            "Prefer recipes that use more pantry ingredients, keep missing ingredients low, and fit the user's time or diet constraints. "
            "Never invent source URLs. "
            "If no recipes fit, explain why briefly and suggest how the user can relax the search. "
            "Return a concise friendly message plus structured recipe recommendations."
        ),
        model_settings=ModelSettings(temperature=0.2),
        tools=[
            search_recipes_by_ingredients,
            calculate_total_time,
            format_recipe_options,
        ],
        output_type=ChefResponse,
    )


def run_chef_agent(
    *,
    config: AppConfig,
    request: CookRequest,
    recipe_client: SpoonacularClient,
    session_id: str,
    chat_history: Sequence[dict[str, object]],
) -> ChefResponse:
    """Run the FridgeForge Chef Agent and return structured recommendations."""

    if not config.has_openai:
        raise ChefAgentError("Missing OPENAI_API_KEY. Add it to your environment to run the Chef Agent.")

    agent = create_chef_agent(recipe_client=recipe_client, model_name=config.openai_model)
    agent_input = _build_input_text(request, chat_history=chat_history)
    trace_metadata = {
        "pantry_count": len(request.pantry),
        "diet": request.filters.diet,
        "max_ready_minutes": request.filters.max_ready_minutes,
        "recipe_limit": request.filters.limit,
    }

    with observe(
        name="chef_agent_request",
        as_type="generation",
        input_payload=request.model_dump(mode="json"),
        metadata=trace_metadata,
        session_id=session_id,
    ) as observation:
        try:
            result = Runner.run_sync(
                agent,
                agent_input,
                max_turns=8,
                run_config=RunConfig(
                    workflow_name="FridgeForge Recipe Request",
                    group_id=session_id,
                    trace_metadata=trace_metadata,
                ),
            )
        except RecipeSearchError:
            raise
        except Exception as exc:
            raise ChefAgentError(f"Chef Agent failed: {exc}") from exc
        finally:
            flush_traces()
            flush_langfuse()

        final_output = result.final_output
        if not isinstance(final_output, ChefResponse):
            raise ChefAgentError("Chef Agent returned an unexpected result shape.")

        if observation is not None:
            observation.update(
                output={
                    "message": final_output.message,
                    "recipe_count": len(final_output.recipes),
                }
            )

        return final_output

