NO_STORE_HEADER = {
    "Cache-Control": {"schema": {"type": "string", "const": "no-store"}}
}

PROTECTED_RESPONSES = {
    200: {"headers": NO_STORE_HEADER},
    401: {
        "description": "Invalid access token",
        "headers": {
            **NO_STORE_HEADER,
            "WWW-Authenticate": {
                "schema": {"type": "string", "const": "Bearer"}
            },
        },
    },
    403: {"description": "Forbidden", "headers": NO_STORE_HEADER},
    422: {"description": "Invalid request", "headers": NO_STORE_HEADER},
    500: {"description": "Technical failure", "headers": NO_STORE_HEADER},
}

NOT_FOUND_RESPONSE = {
    404: {"description": "Not found", "headers": NO_STORE_HEADER}
}
CONFLICT_RESPONSE = {
    409: {"description": "Conflict", "headers": NO_STORE_HEADER}
}
