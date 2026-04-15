from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import fridgeforge.observability as observability
import fridgeforge.persistence as persistence
from fridgeforge.models import RecipeCandidate, RecipeFilters, RecipeRecommendation
from fridgeforge.recipe_api import (
    calculate_total_recipe_minutes,
    normalize_complex_search_recipe,
    normalize_spoonacular_recipe,
    passes_recipe_filters,
)
from fridgeforge.utils import build_shopping_list, build_match_summary, extract_ingredients_from_prompt, parse_ingredient_text


def test_parse_ingredient_text_deduplicates_and_normalizes() -> None:
    assert parse_ingredient_text("Eggs, eggs\nTOMATOES ; basil ") == ["eggs", "tomatoes", "basil"]


def test_parse_ingredient_text_corrects_common_typos() -> None:
    assert parse_ingredient_text("Tomotoes, onnion, spinnach") == ["tomatoes", "onion", "spinach"]


def test_calculate_total_recipe_minutes_prefers_ready_in_minutes() -> None:
    assert calculate_total_recipe_minutes(prep_minutes=10, cook_minutes=15, ready_in_minutes=20) == 20


def test_normalize_spoonacular_recipe_extracts_core_fields() -> None:
    hit = {
        "id": 123,
        "title": "Tomato Rice Skillet",
        "image": "https://example.com/recipe.jpg",
        "usedIngredients": [{"name": "rice"}, {"name": "tomatoes"}],
        "missedIngredients": [{"name": "garlic"}],
    }
    details = {
        "id": 123,
        "title": "Tomato Rice Skillet",
        "sourceUrl": "https://example.com/tomato-rice",
        "sourceName": "Example Kitchen",
        "readyInMinutes": 25,
        "servings": 2,
        "summary": "<b>Comfort food</b> for weeknights.",
        "extendedIngredients": [{"name": "rice"}, {"name": "tomatoes"}, {"name": "garlic"}],
    }

    recipe = normalize_spoonacular_recipe(hit=hit, details=details)

    assert recipe.title == "Tomato Rice Skillet"
    assert recipe.ready_in_minutes == 25
    assert recipe.used_ingredients == ["rice", "tomatoes"]
    assert recipe.missing_ingredients == ["garlic"]
    assert recipe.source_url == "https://example.com/tomato-rice"
    assert recipe.summary == "Comfort food for weeknights."


def test_passes_recipe_filters_respects_diet_and_exclusions() -> None:
    recipe = RecipeCandidate(
        title="Veggie Pasta",
        source_url="https://example.com/veggie-pasta",
        ready_in_minutes=20,
        used_ingredients=["pasta"],
        missing_ingredients=["cheese"],
        all_ingredients=["pasta", "cheese", "spinach"],
    )
    details = {"vegetarian": True, "vegan": False, "glutenFree": False, "dairyFree": False, "cuisines": ["italian"]}

    vegetarian_filters = RecipeFilters(diet="vegetarian", cuisine="italian", exclude_ingredients=[], limit=5)
    excluded_filters = RecipeFilters(exclude_ingredients=["spinach"], limit=5)

    assert passes_recipe_filters(candidate=recipe, details=details, filters=vegetarian_filters) is True
    assert passes_recipe_filters(candidate=recipe, details=details, filters=excluded_filters) is False


def test_build_shopping_list_uses_missing_ingredients_only() -> None:
    recipe = RecipeRecommendation(
        title="Bean Tacos",
        source_url="https://example.com/bean-tacos",
        missing_ingredients=["tortillas", "lime", "lime"],
    )

    shopping_list = build_shopping_list(recipe)

    assert [item.name for item in shopping_list] == ["tortillas", "lime"]


def test_build_match_summary_mentions_extra_shopping() -> None:
    summary = build_match_summary(
        title="Herby Omelette",
        used_ingredients=["eggs", "spinach"],
        missing_ingredients=["goat cheese"],
        ready_in_minutes=15,
    )

    assert "one extra ingredient" in summary
    assert "15 min" in summary


def test_extract_ingredients_from_prompt_parses_common_phrase() -> None:
    assert extract_ingredients_from_prompt(
        "I have Tomotoes, rice, spinach, onion. What can I make in under 30 minutes?"
    ) == ["tomatoes", "rice", "spinach", "onion"]


def test_normalize_complex_search_recipe_uses_pantry_overlap() -> None:
    recipe = normalize_complex_search_recipe(
        details={
            "id": 555,
            "title": "Spinach Rice Skillet",
            "sourceUrl": "https://example.com/skillet",
            "readyInMinutes": 20,
            "servings": 2,
            "summary": "Quick and easy.",
            "extendedIngredients": [
                {"name": "rice"},
                {"name": "spinach"},
                {"name": "onion"},
                {"name": "garlic"},
            ],
        },
        pantry_ingredients=["rice", "spinach", "onion"],
    )

    assert recipe.used_ingredients == ["rice", "spinach", "onion"]
    assert recipe.missing_ingredients == ["garlic"]


def test_observe_reraises_inner_errors_without_contextmanager_failure(monkeypatch) -> None:
    class FakeObservation:
        def __init__(self) -> None:
            self.updates: list[dict[str, object]] = []

        def update(self, **payload: object) -> None:
            self.updates.append(payload)

    fake_observation = FakeObservation()

    class FakeClient:
        @contextmanager
        def start_as_current_observation(self, **_: object):
            yield fake_observation

    monkeypatch.setattr(observability, "get_client", lambda: FakeClient())

    try:
        with observability.observe(name="chef_agent_request") as observation:
            assert observation is fake_observation
            raise ValueError("boom")
    except ValueError as exc:
        assert str(exc) == "boom"
    else:
        raise AssertionError("Expected observe() to re-raise the original error.")

    assert fake_observation.updates[-1] == {"output": {"error": "boom"}}


def test_persistence_round_trip(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(persistence, "STATE_DIR", tmp_path)

    payload = {
        "pantry": ["eggs", "spinach"],
        "chat_history": [{"role": "user", "content": "what can i cook?"}],
        "shopping_list": [{"name": "butter", "checked": False}],
    }

    persistence.save_state("session-123", payload)

    assert persistence.load_state("session-123") == payload
