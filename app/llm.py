import time

from google import genai
from google.genai import types

from .config import GEMINI_API_KEY, GEMINI_FALLBACKS, GEMINI_MODEL

_client = None


def client():
    global _client
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is empty. Put it in your .env file.")
    if _client is None:
        _client = genai.Client(api_key=GEMINI_API_KEY)
    return _client


def _is_busy(e) -> bool:
    return any(k in str(e) for k in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE"))


def _is_missing(e) -> bool:
    return "404" in str(e) or "NOT_FOUND" in str(e)


def _try_models(call, attempts_per_model=2):
    """call(model_name) -> response.
    If Google is busy, retry once, then move on to the next model in the fallback list."""
    models = [GEMINI_MODEL] + [m for m in GEMINI_FALLBACKS if m != GEMINI_MODEL]
    last_error = None
    for model in models:
        for attempt in range(attempts_per_model):
            try:
                return call(model)
            except Exception as e:
                last_error = e
                if _is_missing(e):
                    print(f"[{model}] is not available, trying the next model...")
                    break
                if not _is_busy(e):
                    raise                  # a real error (bad key, bad request): show it straight away
                if attempt + 1 < attempts_per_model:
                    print(f"[{model}] is busy, retrying in 4s...")
                    time.sleep(4)
                else:
                    print(f"[{model}] is still busy, trying the next model...")
    raise RuntimeError(f"All Gemini models were busy or unavailable. Last error: {last_error}")


def complete(system: str, user: str) -> str:
    """One-shot text answer (used later for weekly reports and emails)."""
    config = types.GenerateContentConfig(system_instruction=system)
    response = _try_models(lambda model: client().models.generate_content(
        model=model, contents=user, config=config))
    return (response.text or "").strip()


def run_with_tools(system: str, history, message: str, tools, max_calls: int = 10) -> str:
    """Gemini calls our Python functions by itself (up to max_calls times), then answers.

    history = earlier turns as a list of types.Content; message = the new question.
    """
    config = types.GenerateContentConfig(
        system_instruction=system,
        tools=tools,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(maximum_remote_calls=max_calls),
    )

    def call(model):
        chat = client().chats.create(model=model, config=config, history=history)
        return chat.send_message(message)

    return (_try_models(call).text or "").strip()