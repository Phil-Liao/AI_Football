"""Free-model prediction provider using OpenRouter model fallbacks."""

from __future__ import annotations

import logging
import os
from typing import Any

import dotenv
import pandas as pd
import requests

from prompting import PROMPT_VERSION, build_match_prediction_prompt


MODEL = "google/gemma-4-31b-it:free"
FALLBACK_MODELS = (
    MODEL,
    "nvidia/nemotron-3-ultra-550b-a55b:free",
)
API_URL = "https://openrouter.ai/api/v1/chat/completions"
REQUEST_TIMEOUT_SECONDS = 60

LOGGER = logging.getLogger(__name__)


def get_api_key() -> str:
    """Load the OpenRouter API key from the environment or local .env file."""
    dotenv.load_dotenv()
    api_key = os.getenv("OPEN_ROUTER_KEY")
    if not api_key:
        raise ValueError("OPEN_ROUTER_KEY is not configured")
    return api_key


def predict_match(fixture: dict[str, Any]) -> str | None:
    """Return a short predicted outcome for one Premier League fixture."""
    try:
        api_key = get_api_key()
    except ValueError as error:
        LOGGER.warning("OpenRouter client unavailable: %s", error)
        return None

    prompt = build_match_prediction_prompt(fixture)
    try:
        response = requests.post(
            API_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "models": list(FALLBACK_MODELS),
                "messages": [{"role": "user", "content": prompt}],
                "reasoning": {"enabled": True},
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
        return (message.get("content") or "").strip() or None
    except requests.HTTPError as error:
        response_text = error.response.text[:500] if error.response is not None else ""
        LOGGER.warning(
            "OpenRouter prediction failed with HTTP %s: %s",
            error.response.status_code if error.response is not None else "error",
            response_text or error,
        )
        return None
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        LOGGER.warning("OpenRouter prediction failed: %s", error)
        return None


class OpenRouterFreePredictionModel:
    """Free-model prediction provider routed by OpenRouter."""

    name = "openrouter-free"
    model_id = "openrouter-free"
    prompt_version = PROMPT_VERSION

    def predict_match(self, fixture: dict[str, Any]) -> str | None:
        return predict_match(fixture)


def get_prediction_model() -> OpenRouterFreePredictionModel:
    """Create the OpenRouter free-model prediction provider."""
    return OpenRouterFreePredictionModel()


def predict_upcoming(
    fixtures: pd.DataFrame, prediction_storage: Any | None = None
) -> dict[str, str]:
    """Compatibility wrapper around the model-neutral prediction service."""
    from prediction import predict_upcoming as predict_upcoming_for_model

    return predict_upcoming_for_model(
        get_prediction_model(), fixtures, prediction_storage
    )