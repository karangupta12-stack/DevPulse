"""One bounded JSON completion. Only server code supplies instructions and data."""
import asyncio
from dataclasses import dataclass, field
import json
import re

import httpx
from django.conf import settings
from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from . import budget


MAX_RESPONSE = 32768
MAX_TOKENS = 1024
DEADLINE = 15


class Unavailable(Exception):
    pass


class InvalidAnswer(Exception):
    pass


class Quota(Exception):
    pass


class TimedOut(Exception):
    pass


@dataclass(frozen=True)
class Completion:
    instructions: str = field(repr=False)
    data: dict = field(repr=False)


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    key: str = field(repr=False)


@sensitive_variables()
def selected():
    name = settings.LLM_PROVIDER
    if name not in ("groq", "gemini"):
        raise Unavailable
    key = getattr(settings, name.upper() + "_API_KEY", "")
    model = getattr(settings, name.upper() + "_MODEL", "")
    pattern = r"[\w-]+(?:[.][\w-]+)*"
    if name == "groq":
        pattern += rf"(?:/{pattern})?"
    if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", key)
            or not isinstance(model, str) or len(model) > 128
            or not re.fullmatch(pattern, model, re.ASCII) or key in model
            or model.lower().startswith(("groq/compound", "compound-"))):
        raise Unavailable
    return Provider(name, model, key)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidAnswer
    return result


def groq(provider, prompt, data):
    return ("https://api.groq.com/openai/v1/chat/completions",
            {"Authorization": "Bearer " + provider.key},
            {"model": provider.model, "max_completion_tokens": MAX_TOKENS,
             "messages": [{"role": "system", "content": prompt},
                          {"role": "user", "content": data}],
             "response_format": {"type": "json_object"}})


def gemini(provider, prompt, data):
    return (f"https://generativelanguage.googleapis.com/v1beta/models/{provider.model}:generateContent",
            {"x-goog-api-key": provider.key},
            {"systemInstruction": {"parts": [{"text": prompt}]},
             "contents": [{"role": "user", "parts": [{"text": data}]}],
             "generationConfig": {"responseMimeType": "application/json",
                                  "maxOutputTokens": MAX_TOKENS}})


def normalize(name, envelope):
    if name == "groq":
        choice, = envelope["choices"]
        if choice["finish_reason"] != "stop" or choice["message"].get("tool_calls"):
            raise InvalidAnswer
        content = choice["message"]["content"]
    else:
        candidate, = envelope["candidates"]
        if candidate["finishReason"] != "STOP" or envelope.get("promptFeedback", {}).get("blockReason"):
            raise InvalidAnswer
        part, = candidate["content"]["parts"]
        if set(part) - {"text", "thoughtSignature"}:
            raise InvalidAnswer
        content = part["text"]
    if not isinstance(content, str):
        raise InvalidAnswer
    result = json.loads(content, object_pairs_hook=unique)
    if not isinstance(result, dict):
        raise InvalidAnswer
    return result


async def exchange(provider, completion):
    adapter = {"groq": groq, "gemini": gemini}[provider.name]
    url, headers, body = adapter(provider, completion.instructions, json.dumps(completion.data))
    payload = json.dumps(body).encode()
    if len(payload) > 4096 or provider.key.encode() in payload:
        raise Unavailable
    headers.update({"Content-Type": "application/json", "Accept-Encoding": "identity"})
    request = httpx.Request("POST", url, headers=headers, content=payload,
                            extensions={"timeout": httpx.Timeout(10, connect=4).as_dict()})
    # Direct transport: no redirect processing, ambient proxies, cookies or retries.
    async with httpx.AsyncHTTPTransport(trust_env=False, retries=0) as transport:
        response = await transport.handle_async_request(request)
        try:
            if response.status_code == 429:
                raise Quota
            if response.status_code in (408, 504):
                raise TimedOut
            if response.status_code != 200:
                raise Unavailable
            if response.headers.get("content-encoding", "identity") != "identity":
                raise InvalidAnswer
            raw = bytearray()
            async for chunk in response.aiter_raw():
                if len(raw) + len(chunk) > MAX_RESPONSE:
                    raise InvalidAnswer
                raw.extend(chunk)
        finally:
            await response.aclose()
    result = normalize(provider.name, json.loads(raw.decode(), object_pairs_hook=unique))
    if provider.key in json.dumps(result):
        raise InvalidAnswer
    return result


async def bounded(provider, completion):
    async with asyncio.timeout(DEADLINE):
        return await exchange(provider, completion)


@sensitive_variables()
def generate(completion, *, user_id, token, authorize, verify):
    provider = selected()
    with transaction.atomic():
        authorize(provider)
        budget.reserve(user_id, token, verify)
    try:
        try:
            return asyncio.run(bounded(provider, completion))
        except (httpx.TimeoutException, TimeoutError):
            failure = TimedOut
        except (Quota, TimedOut, InvalidAnswer, Unavailable):
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            failure = InvalidAnswer
        except Exception:
            failure = Unavailable
        # Do not propagate transport exceptions or their request/response objects.
        raise failure()
    finally:
        budget.release(token)
