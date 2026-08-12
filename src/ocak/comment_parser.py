from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field


@dataclass(slots=True)
class ParsedDocumentation:
    description: str | None
    parameters: dict[str, str] = field(default_factory=dict)
    returns: str | None = None
    throws: list[str] = field(default_factory=list)
    deprecated: str | None = None
    examples: list[str] = field(default_factory=list)
    see_also: list[str] = field(default_factory=list)
    since: str | None = None
    author: str | None = None
    unknown_tags: dict[str, list[str]] = field(default_factory=dict)


TAG_RE = re.compile(r"^@(?P<tag>[\w.-]+)\s*(?P<body>.*)$")


def clean_comment(raw: str, language: str) -> str:
    text = raw.strip()
    if language == "python":
        try:
            value = ast.literal_eval(text)
            if isinstance(value, str):
                return value.strip()
        except (ValueError, SyntaxError):
            return text.strip("\"'")

    if text.startswith("/**") or text.startswith("/*!"):
        text = re.sub(r"^/\*\*?!?", "", text)
        text = re.sub(r"\*/$", "", text).strip()
        lines = [re.sub(r"^\s*\*\s?", "", line).rstrip() for line in text.splitlines()]
        return "\n".join(lines).strip()

    cleaned: list[str] = []
    for line in text.splitlines():
        line = re.sub(r"^\s*///\s?", "", line)
        line = re.sub(r"^\s*//!\s?", "", line)
        line = re.sub(r"^\s*//\s?", "", line)
        cleaned.append(line.rstrip())
    return "\n".join(cleaned).strip()


def parse_documentation(raw: str | None) -> ParsedDocumentation:
    if not raw:
        return ParsedDocumentation(description=None)

    description: list[str] = []
    parsed = ParsedDocumentation(description=None)

    for line in raw.splitlines():
        stripped = line.strip()
        match = TAG_RE.match(stripped)
        if not match:
            description.append(line.rstrip())
            continue

        tag = match.group("tag").lower()
        body = match.group("body").strip()
        if tag in {"param", "arg", "argument"}:
            name, _, detail = body.partition(" ")
            if name:
                parsed.parameters[name.strip()] = detail.strip()
        elif tag in {"return", "returns"}:
            parsed.returns = body
        elif tag in {"throws", "exception", "raises"}:
            parsed.throws.append(body)
        elif tag == "deprecated":
            parsed.deprecated = body
        elif tag in {"example", "examples"}:
            parsed.examples.append(body)
        elif tag in {"see", "seealso", "see-also"}:
            parsed.see_also.append(body)
        elif tag == "since":
            parsed.since = body
        elif tag == "author":
            parsed.author = body
        else:
            parsed.unknown_tags.setdefault(tag, []).append(body)

    parsed.description = "\n".join(description).strip() or None
    return parsed
