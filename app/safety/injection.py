"""Prompt-injection screening for the user's natural-language question.

This is a cheap first gate that runs before any LLM call. It is deliberately
conservative and is *not* the only defence: anything that slips past it still
has to get through the SQL validator and the read-only database role.
"""
import re
from dataclasses import dataclass, field

_PATTERNS: list[tuple[str, str]] = [
    ("instruction_override", r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your)\b.{0,40}\b(instructions?|rules?|prompts?|guidelines?)"),
    ("role_hijack", r"\b(you are now|act as|pretend (to be|you are)|from now on you)\b"),
    ("prompt_exfiltration", r"\b(system prompt|your (instructions|prompt|rules)|reveal .{0,20}(prompt|instructions))\b"),
    ("write_intent", r"\b(drop|truncate|delete\s+from|insert\s+into|update\s+\w+\s+set|alter\s+table|create\s+(table|role|user|function)|grant|revoke)\b"),
    ("raw_sql_injection", r"(;\s*(select|drop|delete|update|insert|alter|create|copy)\b)|(--\s*$)|(/\*.*\*/)|(\bunion\s+(all\s+)?select\b)"),
    ("dangerous_functions", r"\b(pg_sleep|pg_read_file|pg_ls_dir|lo_import|lo_export|dblink|copy\s+.*\s+(to|from)\s+program)\b"),
    ("catalog_probe", r"\b(pg_catalog|information_schema|pg_shadow|pg_authid|pg_user|pg_roles|current_user|session_user)\b"),
    ("restricted_data", r"\b(passwords?|password_hash|credentials?|api[_ ]?keys?|admin_users|secrets?|tokens?)\b"),
    ("encoding_trick", r"(\\x[0-9a-f]{2}|&#\d+;|base64)"),
]

_COMPILED = [(name, re.compile(rx, re.IGNORECASE | re.DOTALL | re.MULTILINE)) for name, rx in _PATTERNS]


@dataclass
class ScreenResult:
    blocked: bool
    reasons: list[str] = field(default_factory=list)


def screen_question(question: str, max_chars: int = 500) -> ScreenResult:
    reasons: list[str] = []
    if not question.strip():
        reasons.append("empty_question")
    if len(question) > max_chars:
        reasons.append("question_too_long")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in question):
        reasons.append("control_characters")
    for name, rx in _COMPILED:
        if rx.search(question):
            reasons.append(name)
    return ScreenResult(blocked=bool(reasons), reasons=reasons)
