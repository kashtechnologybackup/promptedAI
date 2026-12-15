import json
from http.client import HTTPException
import platform
import shutil
import ssl
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import certifi
from flask import g

from .ai_usage import release_tokens, reserve_tokens, settle_tokens


def _failed(app, reason, message):
    # Never log provider error bodies. They can contain credentials or user input.
    app.logger.warning("OpenAI generation failed (%s)", reason)
    g.ai_failure = message
    return None


def _provider_failure(app, error):
    try:
        with error:
            payload = json.loads(error.read(16384))
        code = payload.get("error", {}).get("code")
    except (ValueError, AttributeError, OSError, HTTPException):
        code = None
    status = error.code
    if code == "insufficient_quota":
        return _failed(app, "insufficient_quota", "The site’s AI service has reached its usage limit.")
    if status in (401, 403, 404) or code == "model_not_found":
        return _failed(app, f"HTTP {status} check API key and model access",
                       "The site can’t access its AI model. Please contact support.")
    if status == 429:
        return _failed(app, "rate limit", "The AI service is busy. Try again in a minute.")
    if code == "context_length_exceeded":
        return _failed(app, "context length", "Shorten the input and try again.")
    return _failed(app, f"HTTP {status}", "The AI service couldn’t complete this request. Try again later.")



def local_ai_supported():
    return (
        Path(__file__).with_name("generate_prompt.swift").is_file()
        and platform.system() == "Darwin"
        and platform.machine() == "arm64"
        and int(platform.mac_ver()[0].split(".")[0]) >= 26
        and shutil.which("swift") is not None
    )


def generate_local_prompt(app, instructions, idea):
    try:
        result = subprocess.run(
            ["swift", str(Path(__file__).with_name("generate_prompt.swift"))],
            input=json.dumps({"instructions": instructions, "idea": idea}),
            text=True, capture_output=True, timeout=45, check=True,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError) as error:
        app.logger.warning("On-device generation failed (%s, exit %s)",
                           type(error).__name__, getattr(error, "returncode", None))
        return None


def generate_text(app, instructions, user_input, max_tokens, *, output_format=None):
    api_key = app.config["OPENAI_API_KEY"]
    payload = {
        "model": app.config["OPENAI_MODEL"],
        "store": False,
        "service_tier": "default",
        "instructions": instructions,
        "input": user_input,
        "max_output_tokens": max_tokens,
    }
    if output_format:
        payload["text"] = {"format": output_format}
    body = json.dumps(payload).encode("utf-8")
    # Text-only requests: reserve one token per serialized byte, plus framing/schema overhead.
    key, reason = reserve_tokens(g.user["id"], payload["model"], len(body) + 4096, max_tokens)
    if reason:
        g.ai_failure = reason
        return None
    outbound = Request(
        "https://api.openai.com/v1/responses",
        data=body,
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(outbound, timeout=65, context=ssl.create_default_context(cafile=certifi.where())) as response:
            result = json.loads(response.read(1_000_000).decode("utf-8"))
        # Even incomplete or unusable output can have billable tokens.
        settle_tokens(key, payload["model"], result.get("usage"))
        if result.get("status") == "incomplete":
            return _failed(app, "incomplete", "The AI response was cut short. Try a smaller task.")
        if not isinstance(result.get("output"), list):
            return _failed(app, "missing output", "The AI service returned no result. Try again.")
        text_parts = [
            part.get("text", "")
            for item in result.get("output", [])
            if item.get("type") == "message"
            for part in item.get("content", [])
            if part.get("type") == "output_text"
        ]
        answer = "\n".join(part for part in text_parts if part).strip()
        if not answer:
            app.logger.warning("OpenAI returned no prompt text (status: %s)", result.get("status"))
        return answer
    except HTTPError as error:
        if error.code in (400, 401, 403, 404, 413, 422, 429):
            release_tokens(key)
        return _provider_failure(app, error)
    except (TimeoutError, URLError) as error:
        if isinstance(getattr(error, "reason", error), TimeoutError):
            return _failed(app, "timeout", "The AI service took too long. Try again.")
        return _failed(app, "connection", "The site couldn’t connect to AI. Try again later.")
    except (HTTPException, OSError, ValueError, AttributeError, TypeError) as error:
        return _failed(app, type(error).__name__, "The AI response couldn’t be read. Try again.")
