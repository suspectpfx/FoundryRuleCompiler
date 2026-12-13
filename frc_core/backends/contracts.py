"""Strict structural contracts used by the retained geometry scopes."""


def exact(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError("Missing or unexpected scope fields")
