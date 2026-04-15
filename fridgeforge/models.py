from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


DietOption = Literal["any", "vegetarian", "vegan", "gluten free", "dairy free"]


class RecipeFilters(BaseModel):
    """Sidebar filters plus agent-inferred constraints for recipe search."""

    model_config = ConfigDict(extra="forbid")

    max_ready_minutes: int | None = Field(default=None, ge=1, le=300)
    diet: DietOption = "any"
    cuisine: str | None = None
    exclude_ingredients: list[str] = Field(default_factory=list)
    limit: int = Field(default=5, ge=1, le=5)


class CookRequest(BaseModel):
    """User request passed into the Chef Agent."""

    model_config = ConfigDict(extra="forbid")

    pantry: list[str] = Field(default_factory=list)
    user_prompt: str = Field(min_length=1)
    filters: RecipeFilters = Field(default_factory=RecipeFilters)


class RecipeCandidate(BaseModel):
    """Normalized recipe payload independent from Spoonacular response shape."""

    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    title: str
    source_url: str
    source_name: str = "Spoonacular"
    image_url: str | None = None
    ready_in_minutes: int | None = Field(default=None, ge=1)
    prep_minutes: int | None = Field(default=None, ge=1)
    cook_minutes: int | None = Field(default=None, ge=1)
    servings: int | None = Field(default=None, ge=1)
    used_ingredients: list[str] = Field(default_factory=list)
    missing_ingredients: list[str] = Field(default_factory=list)
    all_ingredients: list[str] = Field(default_factory=list)
    summary: str = ""
    match_score: float = 0.0


class RecipeRecommendation(BaseModel):
    """Structured recipe output rendered in the UI."""

    model_config = ConfigDict(extra="forbid")

    title: str
    source_url: str
    source_name: str = "Spoonacular"
    image_url: str | None = None
    ready_in_minutes: int | None = Field(default=None, ge=1)
    servings: int | None = Field(default=None, ge=1)
    used_ingredients: list[str] = Field(default_factory=list)
    missing_ingredients: list[str] = Field(default_factory=list)
    summary: str = Field(
        default="",
        description="One or two short sentences about why this recipe matches the pantry and request.",
    )


class ShoppingListItem(BaseModel):
    """Simple shopping-list entry for the selected recipe."""

    model_config = ConfigDict(extra="forbid")

    name: str
    checked: bool = False


class ChefResponse(BaseModel):
    """Final structured output from the Chef Agent."""

    model_config = ConfigDict(extra="forbid")

    message: str
    recipes: list[RecipeRecommendation] = Field(default_factory=list)

