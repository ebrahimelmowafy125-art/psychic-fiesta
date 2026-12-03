"""
Gemini REST API client for EarthSignal chatbot.

Handles:
- Gemini text generation
- Embeddings
- Network errors
- Rate limits (429)
- Temporary server errors (503)
- Fallback models
"""

import time
import requests

BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiError(Exception):
    """
    Error kinds:
    auth | quota | not_found | bad_request
    server | network | blocked | empty
    """

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------
# Error details
# ---------------------------------------------------------

def _get_error_message(response):
    """Extract useful error information from Google's response."""

    try:
        body = response.json()
        error = body.get("error", {})

        message = error.get("message", "")
        description = error.get("description", "")
        details = error.get("details", [])

        parts = []

        if message:
            parts.append(message)

        if description:
            parts.append(description)

        if details:
            parts.append(f"Details: {details}")

        return " | ".join(parts)[:1000]

    except (ValueError, AttributeError):
        return response.text[:500]


# ---------------------------------------------------------
# HTTP POST
# ---------------------------------------------------------

def _post(path, key, payload, timeout, retries=1):
    """
    Send a request to Gemini.

    429:
        Do not retry the same model.
        Let the fallback system try another model.

    503 / 5xx:
        Retry with a short increasing delay.

    Network errors:
        Retry a limited number of times.
    """

    last_error = None

    for attempt in range(retries + 1):

        try:
            response = requests.post(
                f"{BASE}/{path}",
                json=payload,
                timeout=timeout,
                headers={
                    "x-goog-api-key": key,
                    "Content-Type": "application/json"
                }
            )

        except requests.RequestException as e:

            last_error = GeminiError(
                "network",
                f"Could not reach Gemini: {type(e).__name__}"
            )

            if attempt < retries:
                time.sleep(min(2 ** attempt, 4))
                continue

            raise last_error

        # Success
        if response.status_code == 200:

            try:
                return response.json()

            except ValueError:
                raise GeminiError(
                    "server",
                    "Gemini returned an invalid JSON response."
                )

        # Read Google error details
        error_message = _get_error_message(response)

        # Authentication errors
        if response.status_code in (401, 403):

            raise GeminiError(
                "auth",
                f"Gemini rejected the API key ({response.status_code}). "
                f"{error_message}"
            )

        # Model not found
        if response.status_code == 404:

            raise GeminiError(
                "not_found",
                f"Model not found: {path.split(':')[0]}. "
                f"{error_message}"
            )

        # Invalid request
        if response.status_code == 400:

            raise GeminiError(
                "bad_request",
                f"Gemini rejected the request: {error_message}"
            )

        # Rate limit
        if response.status_code == 429:

            raise GeminiError(
                "quota",
                f"Gemini returned HTTP 429: {error_message}"
            )

        # Temporary server errors
        if response.status_code >= 500:

            last_error = GeminiError(
                "server",
                f"Gemini returned HTTP {response.status_code}: "
                f"{error_message}"
            )

            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue

            raise last_error

        # Other unexpected errors
        raise GeminiError(
            "server",
            f"Unexpected HTTP {response.status_code}: "
            f"{error_message}"
        )

    raise last_error or GeminiError(
        "server",
        "Gemini request failed."
    )


# ---------------------------------------------------------
# Generate text
# ---------------------------------------------------------

def generate(
    key,
    model,
    system,
    contents,
    max_tokens=2048,
    thinking_level="",
    timeout=50
):
    """
    Generate an answer using Gemini.

    contents:
    [
        {
            "role": "user",
            "parts": [{"text": "Hello"}]
        }
    ]
    """

    generation_config = {
        "maxOutputTokens": max_tokens
    }

    if thinking_level:
        generation_config["thinkingConfig"] = {
            "thinkingLevel": thinking_level
        }

    payload = {
        "system_instruction": {
            "parts": [
                {"text": system}
            ]
        },
        "contents": contents,
        "generationConfig": generation_config
    }

    data = _post(
        f"models/{model}:generateContent",
        key,
        payload,
        timeout
    )

    candidates = data.get("candidates") or []

    if not candidates:

        reason = (
            data.get("promptFeedback") or {}
        ).get("blockReason")

        raise GeminiError(
            "blocked" if reason else "empty",
            f"No answer returned: {reason or 'empty response'}"
        )

    parts = (
        candidates[0].get("content") or {}
    ).get("parts") or []

    answer_text = "".join(
        part.get("text", "")
        for part in parts
        if not part.get("thought")
    ).strip()

    if not answer_text:

        finish_reason = candidates[0].get("finishReason")

        kind = (
            "blocked"
            if finish_reason in ("SAFETY", "RECITATION")
            else "empty"
        )

        raise GeminiError(
            kind,
            "Gemini returned an empty answer."
        )

    return answer_text


# ---------------------------------------------------------
# Fallback models
# ---------------------------------------------------------

def generate_with_fallback(
    key,
    models,
    system,
    contents,
    **kwargs
):
    """
    Try configured models in order.

    Move to the next model when:
    - Model is not found (404)
    - Rate limit is reached (429)
    - Temporary server failure remains after retries (5xx)

    Authentication and invalid request errors are not retried
    with other models.
    """

    unique_models = []

    for model in models:

        if not model:
            continue

        model = str(model).strip()

        if model and model not in unique_models:
            unique_models.append(model)

    if not unique_models:

        raise GeminiError(
            "not_found",
            "No Gemini model configured."
        )

    errors = []

    for model in unique_models:

        try:

            answer = generate(
                key,
                model,
                system,
                contents,
                **kwargs
            )

            return answer, model

        except GeminiError as error:

            # Only these errors can justify trying
            # another model.
            if error.kind not in (
                "not_found",
                "quota",
                "server"
            ):
                raise

            errors.append(
                f"{model}: {str(error)}"
            )

            continue

    # All configured models failed
    last_error = error

    raise GeminiError(
        last_error.kind,
        "All configured Gemini models failed. "
        + " | ".join(errors)[-1500:]
    )


# ---------------------------------------------------------
# Embeddings
# ---------------------------------------------------------

def embed(
    key,
    model,
    texts,
    batch=50,
    timeout=60
):
    """
    Generate embeddings using Gemini.

    Returns one vector for each input text.
    """

    output_vectors = []

    for i in range(0, len(texts), batch):

        chunk = texts[i:i + batch]

        payload = {
            "requests": [
                {
                    "model": f"models/{model}",
                    "content": {
                        "parts": [
                            {"text": text[:8000]}
                        ]
                    }
                }
                for text in chunk
            ]
        }

        data = _post(
            f"models/{model}:batchEmbedContents",
            key,
            payload,
            timeout
        )

        vectors = [
            item["values"]
            for item in data.get("embeddings", [])
        ]

        if len(vectors) != len(chunk):

            raise GeminiError(
                "empty",
                "Embedding response had the wrong size."
            )

        output_vectors.extend(vectors)

    return output_vectors