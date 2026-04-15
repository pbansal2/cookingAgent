from __future__ import annotations

import html
import re
from collections.abc import Iterable, Sequence
from difflib import get_close_matches

from fridgeforge.models import RecipeRecommendation, ShoppingListItem

SPLIT_PATTERN = re.compile(r"[\n,;/|]+")
NON_ALNUM_PATTERN = re.compile(r"[^a-z0-9\s-]")
MULTISPACE_PATTERN = re.compile(r"\s+")
HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
PROMPT_INGREDIENT_HINTS = re.compile(
    r"(?:i have|using|with|from)\s+(.*?)(?:what can i|what should i|can i make|can i cook|under \d+|$)",
    re.IGNORECASE,
)
COMMON_INGREDIENT_CORRECTIONS = {
    "tomotoes": "tomatoes",
    "tomatos": "tomatoes",
    "tomatoe": "tomatoes",
    "mushroms": "mushrooms",
    "muschrooms": "mushrooms",
    "onoin": "onion",
    "onnion": "onion",
    "spinnach": "spinach",
    "garilic": "garlic",
    "cheeze": "cheese",
    "pastaa": "pasta",
}
COMMON_INGREDIENT_VOCAB = {
    "tomatoes",
    "tomato",
    "rice",
    "spinach",
    "onion",
    "garlic",
    "egg",
    "eggs",
    "cheese",
    "beans",
    "broth",
    "pasta",
    "mushrooms",
    "pepper",
    "peppers",
    "potato",
    "potatoes",
    "chickpeas",
    "lentils",
    "basil",
    "corn",
    "carrot",
    "carrots",
}
STOPWORD_INGREDIENTS = {
    "i",
    "have",
    "what",
    "can",
    "cook",
    "make",
    "with",
    "using",
    "from",
    "under",
    "minute",
    "minutes",
    "for",
    "dinner",
    "lunch",
    "tonight",
    "and",
}


def normalize_ingredient(text: str) -> str:
    """Normalize ingredient text for matching and deduplication."""

    lowered = text.strip().lower()
    lowered = NON_ALNUM_PATTERN.sub(" ", lowered)
    lowered = MULTISPACE_PATTERN.sub(" ", lowered)
    lowered = lowered.strip()
    if not lowered:
        return ""

    corrected = COMMON_INGREDIENT_CORRECTIONS.get(lowered, lowered)
    if corrected == lowered:
        close_match = get_close_matches(lowered, COMMON_INGREDIENT_VOCAB, n=1, cutoff=0.88)
        if close_match:
            corrected = close_match[0]

    return corrected


def parse_ingredient_text(raw_text: str | Iterable[str]) -> list[str]:
    """Parse free-form ingredient input into a normalized, deduplicated list."""

    if isinstance(raw_text, str):
        parts = SPLIT_PATTERN.split(raw_text)
    else:
        parts = list(raw_text)

    cleaned: list[str] = []
    seen: set[str] = set()
    for part in parts:
        normalized = normalize_ingredient(str(part))
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        cleaned.append(normalized)
    return cleaned


def display_ingredient(ingredient: str) -> str:
    """Convert normalized ingredients into a user-facing label."""

    return ingredient.title()


def format_minutes(minutes: int | None) -> str:
    """Render minutes for cards and badges."""

    if minutes is None:
        return "Time varies"
    if minutes < 60:
        return f"{minutes} min"

    hours, remaining = divmod(minutes, 60)
    if remaining == 0:
        return f"{hours} hr"
    return f"{hours} hr {remaining} min"


def strip_html(raw_html: str | None) -> str:
    """Remove HTML tags from API summaries."""

    if not raw_html:
        return ""
    text = html.unescape(raw_html)
    text = HTML_TAG_PATTERN.sub(" ", text)
    text = MULTISPACE_PATTERN.sub(" ", text)
    return text.strip()


def build_match_summary(
    *,
    title: str,
    used_ingredients: Sequence[str],
    missing_ingredients: Sequence[str],
    ready_in_minutes: int | None,
) -> str:
    """Create a concise recipe-match explanation."""

    used = ", ".join(display_ingredient(item) for item in used_ingredients[:3]) or "what you already have"
    missing_count = len(missing_ingredients)
    time_phrase = format_minutes(ready_in_minutes).lower()

    if missing_count == 0:
        return f"{title} makes strong use of {used} and should come together in about {time_phrase}."
    if missing_count == 1:
        missing = display_ingredient(missing_ingredients[0])
        return f"{title} uses {used} and only asks for one extra ingredient: {missing}. Total time is about {time_phrase}."
    return (
        f"{title} uses {used} and keeps the extra shopping light with {missing_count} missing ingredients. "
        f"Total time is about {time_phrase}."
    )


def build_shopping_list(recipe: RecipeRecommendation) -> list[ShoppingListItem]:
    """Generate a shopping list from one selected recipe."""

    return [ShoppingListItem(name=item) for item in parse_ingredient_text(recipe.missing_ingredients)]


def extract_ingredients_from_prompt(prompt: str) -> list[str]:
    """Pull likely ingredient phrases out of common pantry-style prompts."""

    match = PROMPT_INGREDIENT_HINTS.search(prompt.lower())
    candidate_text = match.group(1) if match else prompt
    ingredients = [
        item
        for item in parse_ingredient_text(candidate_text.replace(" and ", ", "))
        if item not in STOPWORD_INGREDIENTS and not item.isdigit()
    ]
    return ingredients


def compress_chat_history(messages: Sequence[dict[str, object]], limit: int = 4) -> str:
    """Build a lightweight conversation context for the agent."""

    recent = messages[-limit:]
    lines: list[str] = []
    for message in recent:
        role = str(message.get("role", "user")).title()
        content = str(message.get("content", "")).strip()
        if content:
            lines.append(f"{role}: {content}")
    return "\n".join(lines)
