import json
import platform
import shutil
import ssl
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import certifi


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
        "instructions": instructions,
        "input": user_input,
        "max_output_tokens": max_tokens,
    }
    if output_format:
        payload["text"] = {"format": output_format}
    outbound = Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(outbound, timeout=35, context=ssl.create_default_context(cafile=certifi.where())) as response:
            result = json.loads(response.read(1_000_000).decode("utf-8"))
        if result.get("status") == "incomplete":
            app.logger.warning("OpenAI response was incomplete")
            return None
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
        app.logger.warning("OpenAI request failed with HTTP %s", error.code)
        return None
    except (URLError, TimeoutError, json.JSONDecodeError, UnicodeError) as error:
        app.logger.warning("OpenAI request failed (%s)", type(error).__name__)
        return None
