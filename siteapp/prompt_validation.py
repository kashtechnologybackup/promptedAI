"""Content rules for plain-text prompts. Always escape output and bind SQL values."""

import html
import re
import unicodedata
from urllib.parse import unquote


_PROFANITY_WORDS = (
    "arse", "arsehole", "ass", "asshole", "asshat", "asswipe", "bastard",
    "bastards", "badass", "bitch", "bitches", "bitching", "bitchy",
    "bollocks", "bugger", "bullshit", "bullshitter", "bullshitting", "cock",
    "cockblock", "cocks", "cocksucker", "crap", "crappy", "cunt", "cunts",
    "damn", "damned", "dammit", "dick", "dicks", "dickhead", "douche",
    "douchebag", "fuck", "fck", "fuk", "fucked", "fucker", "fuckers",
    "fucking", "fucks", "goddamn", "goddammit", "hell", "jackass",
    "jackasses", "motherfucker", "motherfuckers", "motherfucking", "piss",
    "pissed", "pisses", "pissing", "prick", "shit", "shite", "shithead",
    "shitheads", "shits", "shitting", "shitty", "slut", "sluts", "twat",
    "twats", "wanker", "wankers", "whore", "whores",
)
_PROFANITY_PATTERN = re.compile(
    r"(?<![^\W_])(?:"
    + "|".join(
        r"[\W_]*".join(re.escape(character) + "+" for character in word)
        for word in _PROFANITY_WORDS
    )
    + r")(?![^\W_])",
    re.IGNORECASE,
)

# Reject active markup and script URLs, while allowing comparisons and ordinary prose.
_ACTIVE_CONTENT = re.compile(
    r"<\s*/?\s*(?:script|iframe|object|embed|svg|math|link|meta|base|style|form)\b"
    r"|<[^<>]*\s(?:on[a-z]+|srcdoc)\s*="
    r"|\b(?:javascript|vbscript)\s*:|\bdata\s*:\s*(?:text/html|image/svg\+xml)"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]"
)
_SUBSTITUTIONS = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t",
                                "@": "a", "$": "s", "!": "i"})


def prompt_error(*fields):
    """Inspect a normalized copy only. Keep the user's original formatting."""
    for field in fields:
        decoded = html.unescape(unquote(field))
        text = "".join(c for c in unicodedata.normalize("NFKD", decoded).casefold()
                       if unicodedata.category(c) not in {"Mn", "Cf"})
        if _ACTIVE_CONTENT.search(text):
            return "Use plain text. Remove active HTML, script links, or control characters."
        if _PROFANITY_PATTERN.search(text) or _PROFANITY_PATTERN.search(text.translate(_SUBSTITUTIONS)):
            return "Profanity isn't allowed. Please reword your prompt or title."
    return None
