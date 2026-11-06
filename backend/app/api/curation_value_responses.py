"""OpenAPI responses for curated measurement value edits."""

EDIT_VALUE_RESPONSES = {
    422: {
        "description": "Validation Error",
        "content": {
            "application/json": {
                "schema": {
                    "anyOf": [
                        {"$ref": "#/components/schemas/HTTPValidationError"},
                        {
                            "type": "object",
                            "required": ["detail"],
                            "properties": {
                                "detail": {
                                    "type": "object",
                                    "required": ["code"],
                                    "properties": {
                                        "code": {
                                            "type": "string",
                                            "const": "value_kind_change",
                                        },
                                    },
                                },
                            },
                        },
                    ],
                },
            },
        },
    },
}
