from app.core.security.action_tokens import (
    generate_action_token,
    hash_action_token,
)


def generate_refresh_token() -> str:
    return generate_action_token()


def hash_refresh_token(token: str) -> str:
    return hash_action_token(token)
