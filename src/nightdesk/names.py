"""Reject sentences and joke phrases used as a person's name.

A real uncommon name still passes. The check is local, so it does not spend a free-model call.
"""

from __future__ import annotations

import re

TOKEN = re.compile(r"[A-Za-z][A-Za-z'\-]{1,29}")
COMMANDS = {
    "home", "save", "sign", "shop", "stats", "wider", "narrower", "drop",
    "extend", "phone", "cart", "checkout", "help", "commands", "list", "saved",
    "water", "electrical", "electric", "gas", "lock", "lockout", "appliances",
    "maintenance", "register", "email", "tickets", "ticket",
    "admin", "exit", "back", "show", "delete", "update", "create",
}
BLOCK = {
    "a", "an", "the", "and", "or", "of", "to", "for", "from", "with", "about",
    "me", "my", "you", "your", "i", "im", "am", "is", "are", "was", "be", "do",
    "tell", "write", "draft", "make", "give", "show", "say", "please", "hello",
    "hi", "hey", "what", "who", "why", "how", "where", "when", "which",
    "funny", "funnier", "joke", "jokes", "poem", "poems", "taco", "capital",
    "ocean", "hiring", "job", "resume", "essay", "lyrics", "song", "movie",
    "fake", "test", "asdf", "qwerty", "haha", "lol", "lmao", "name", "first",
    "last", "apartment", "none", "yes", "no", "not", "this", "that", "just",
    "want", "need", "can", "could", "would", "should", "into", "onto", "than",
    "then", "them", "they", "their", "our", "we", "us", "it", "its", "on", "in",
    "at", "by", "as", "if", "so", "but", "because", "really", "very", "good",
    "bad", "new", "old", "big", "some", "any", "all", "here", "there",
}


def accept_name(text: str) -> bool:
    raw = " ".join((text or "").replace("?", " ").split())
    if not raw or raw.lower() in COMMANDS or raw.lower() in BLOCK:
        return False
    parts = raw.split()
    if not 1 <= len(parts) <= 2:
        return False
    for part in parts:
        token = part.strip("-'")
        if TOKEN.fullmatch(part) is None or len(token) < 2:
            return False
        if token.lower() in BLOCK or token.lower() in COMMANDS:
            return False
    return True