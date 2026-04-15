from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import requests

from fridgeforge.models import RecipeCandidate, RecipeFilters
from fridgeforge.utils import parse_ingredient_text, strip_html


class RecipeSearchError(RuntimeError):
    """Raised when recipe search fails or configuration is incomplete."""


def calculate_total_recipe_minutes(
    *,
    prep_minutes: int | None,
    cook_minutes: int | None,
    ready_in_minutes: int | None,
) -> int | None:
    """Resolve a single total-time value from partial recipe timing fields."""

    if ready_in_minutes:
        return ready_in_minutes
    if prep_minutes and cook_minutes:
        return prep_minutes + cook_minutes
    return prep_minutes or cook_minutes


def passes_recipe_filters(
    *,
    candidate: RecipeCandidate,
    details: dict[str, Any],
    filters: RecipeFilters,
) -> bool:
    """Apply UI and agent filters after normalization."""

    if filters.max_ready_minutes and candidate.ready_in_minutes:
        if candidate.ready_in_minutes > filters.max_ready_minutes:
            return False

    if filters.cuisine:
        cuisines = [str(cuisine).lower() for cuisine in details.get("cuisines", [])]
        if filters.cuisine.lower() not in cuisines:
            return False

    diet_key_map = {
        "vegetarian": "vegetarian",
        "vegan": "vegan",
        "gluten free": "glutenFree",
        "dairy free": "dairyFree",
    }
    if filters.diet != "any":
        diet_key = diet_key_map[filters.diet]
        if not bool(details.get(diet_key)):
            return False

    if filters.exclude_ingredients:
        candidate_ingredients = set(parse_ingredient_text(candidate.all_ingredients))
        if candidate_ingredients.intersection(filters.exclude_ingredients):
            return False

    return True


def normalize_spoonacular_recipe(
    *,
    hit: dict[str, Any],
    details: dict[str, Any],
) -> RecipeCandidate:
    """Convert Spoonacular responses into the app's internal recipe schema."""

    used_ingredients = [item.get("name", "") for item in hit.get("usedIngredients", [])]
    missing_ingredients = [item.get("name", "") for item in hit.get("missedIngredients", [])]
    all_ingredients = [
        item.get("name", "")
        for item in details.get("extendedIngredients", [])
        if item.get("name")
    ]

    ready_in_minutes = calculate_total_recipe_minutes(
        prep_minutes=details.get("preparationMinutes"),
        cook_minutes=details.get("cookingMinutes"),
        ready_in_minutes=details.get("readyInMinutes") or hit.get("readyInMinutes"),
    )

    summary = strip_html(details.get("summary"))
    used_count = len(parse_ingredient_text(used_ingredients))
    missing_count = len(parse_ingredient_text(missing_ingredients))
    time_bonus = 0.0 if ready_in_minutes is None else max(0.0, 60 - min(ready_in_minutes, 60)) / 100

    return RecipeCandidate(
        id=details.get("id") or hit.get("id"),
        title=str(details.get("title") or hit.get("title") or "Untitled Recipe"),
        source_url=str(
            details.get("sourceUrl")
            or details.get("spoonacularSourceUrl")
            or "https://spoonacular.com/food-api"
        ),
        source_name=str(details.get("sourceName") or "Spoonacular"),
        image_url=details.get("image") or hit.get("image"),
        ready_in_minutes=ready_in_minutes,
        prep_minutes=details.get("preparationMinutes"),
        cook_minutes=details.get("cookingMinutes"),
        servings=details.get("servings"),
        used_ingredients=parse_ingredient_text(used_ingredients),
        missing_ingredients=parse_ingredient_text(missing_ingredients),
        all_ingredients=parse_ingredient_text(all_ingredients),
        summary=summary,
        match_score=(used_count * 2) - missing_count + time_bonus,
    )


def normalize_complex_search_recipe(
    *,
    details: dict[str, Any],
    pantry_ingredients: Sequence[str],
) -> RecipeCandidate:
    """Normalize complexSearch recipe results using pantry overlap heuristics."""

    pantry_set = set(parse_ingredient_text(pantry_ingredients))
    all_ingredients = [
        item.get("name", "")
        for item in details.get("extendedIngredients", [])
        if item.get("name")
    ]
    normalized_all = parse_ingredient_text(all_ingredients)
    used_ingredients = [item for item in normalized_all if item in pantry_set]
    missing_ingredients = [item for item in normalized_all if item not in pantry_set]

    ready_in_minutes = calculate_total_recipe_minutes(
        prep_minutes=details.get("preparationMinutes"),
        cook_minutes=details.get("cookingMinutes"),
        ready_in_minutes=details.get("readyInMinutes"),
    )
    summary = strip_html(details.get("summary"))
    used_count = len(used_ingredients)
    missing_count = len(missing_ingredients)
    time_bonus = 0.0 if ready_in_minutes is None else max(0.0, 60 - min(ready_in_minutes, 60)) / 100

    return RecipeCandidate(
        id=details.get("id"),
        title=str(details.get("title") or "Untitled Recipe"),
        source_url=str(
            details.get("sourceUrl")
            or details.get("spoonacularSourceUrl")
            or "https://spoonacular.com/food-api"
        ),
        source_name=str(details.get("sourceName") or "Spoonacular"),
        image_url=details.get("image"),
        ready_in_minutes=ready_in_minutes,
        prep_minutes=details.get("preparationMinutes"),
        cook_minutes=details.get("cookingMinutes"),
        servings=details.get("servings"),
        used_ingredients=used_ingredients,
        missing_ingredients=missing_ingredients,
        all_ingredients=normalized_all,
        summary=summary,
        match_score=(used_count * 2) - missing_count + time_bonus,
    )


class SpoonacularClient:
    """Small API client responsible for finding and normalizing recipe options."""

    def __init__(
        self,
        api_key: str | None,
        *,
        session: requests.Session | None = None,
        base_url: str = "https://api.spoonacular.com",
    ):
        self.api_key = api_key
        self.session = session or requests.Session()
        self.base_url = base_url.rstrip("/")

    def search_recipes_by_ingredients(
        self,
        *,
        ingredients: Sequence[str],
        filters: RecipeFilters,
    ) -> list[RecipeCandidate]:
        """Search recipes using pantry ingredients and normalize the results."""

        normalized_ingredients = parse_ingredient_text(ingredients)
        if not normalized_ingredients:
            raise RecipeSearchError("Please add at least one ingredient before searching.")

        if not self.api_key:
            raise RecipeSearchError(
                "Missing SPOONACULAR_API_KEY. Add it to your environment to enable recipe search."
            )

        ingredient_query = ",".join(normalized_ingredients)
        find_results = self._request(
            "/recipes/findByIngredients",
            params={
                "ingredients": ingredient_query,
                "number": min(filters.limit * 2, 10),
                "ranking": 2,
                "ignorePantry": True,
            },
        )

        candidates: list[RecipeCandidate] = []
        for hit in find_results:
            details = self._request(f"/recipes/{hit['id']}/information")
            candidate = normalize_spoonacular_recipe(hit=hit, details=details)
            if passes_recipe_filters(candidate=candidate, details=details, filters=filters):
                candidates.append(candidate)

        if not candidates:
            candidates = self._search_with_complex_fallback(
                ingredients=normalized_ingredients,
                filters=filters,
            )

        candidates.sort(
            key=lambda recipe: (
                -recipe.match_score,
                len(recipe.missing_ingredients),
                recipe.ready_in_minutes or 999,
            )
        )
        return candidates[: filters.limit]

    def _search_with_complex_fallback(
        self,
        *,
        ingredients: Sequence[str],
        filters: RecipeFilters,
    ) -> list[RecipeCandidate]:
        """Fall back to broader recipe search when ingredient-only search is too sparse."""

        params: dict[str, Any] = {
            "includeIngredients": ",".join(ingredients),
            "fillIngredients": True,
            "addRecipeInformation": True,
            "number": min(filters.limit * 3, 15),
            "sort": "max-used-ingredients",
            "sortDirection": "desc",
        }
        if filters.max_ready_minutes:
            params["maxReadyTime"] = filters.max_ready_minutes
        if filters.diet != "any":
            params["diet"] = filters.diet
        if filters.cuisine:
            params["cuisine"] = filters.cuisine
        if filters.exclude_ingredients:
            params["excludeIngredients"] = ",".join(filters.exclude_ingredients)

        results = self._request("/recipes/complexSearch", params=params)
        raw_hits = results.get("results", []) if isinstance(results, dict) else []

        candidates: list[RecipeCandidate] = []
        for hit in raw_hits:
            candidate = normalize_complex_search_recipe(details=hit, pantry_ingredients=ingredients)
            if passes_recipe_filters(candidate=candidate, details=hit, filters=filters):
                candidates.append(candidate)
        return candidates

    def _request(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        merged_params = {"apiKey": self.api_key}
        if params:
            merged_params.update(params)

        try:
            response = self.session.get(
                f"{self.base_url}{path}",
                params=merged_params,
                timeout=20,
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            raise RecipeSearchError(f"Spoonacular request failed: {exc}") from exc
