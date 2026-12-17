"""Compile consumer contracts. The order payload never appears in migration evidence."""

from engine.project import RULES


def sarif(findings):
    return {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "parcelcut",
                        "version": "1.0.0",
                        "rules": [
                            {
                                "id": code,
                                "shortDescription": {"text": text},
                                "properties": {"weight": weight},
                            }
                            for code, (weight, text) in RULES.items()
                        ],
                    }
                },
                "results": [
                    {
                        "ruleId": rule,
                        "level": "error" if blocked else "warning",
                        "message": {"text": reason},
                        "properties": {"check": ref},
                    }
                    for rule, blocked, reason, ref in findings
                ],
            }
        ],
    }


def schema_export(plan):
    return {
        k: {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
        for k, schema in plan.schemas.items()
    }


def consumer_api(plan):
    return {
        "openapi": "3.1.0",
        "info": {"title": "Approved order views", "version": "1.0.0"},
        "paths": {
            "/v1/project": {
                "post": {
                    "operationId": "projectOrder",
                    "security": [{"grant": []}],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": [
                                        "purpose",
                                        "customer_id",
                                        "order_id",
                                        "order",
                                        "store",
                                    ],
                                    "properties": {
                                        "store": {
                                            "type": "string",
                                            "pattern": "^[a-z][a-z0-9-]{1,39}$",
                                        },
                                        "purpose": {"type": "string", "enum": sorted(plan.schemas)},
                                        "order_id": {
                                            "type": "integer",
                                            "minimum": 1,
                                            "maximum": 2147483647,
                                        },
                                        "customer_id": {
                                            "type": "integer",
                                            "minimum": 1,
                                            "maximum": 2147483647,
                                        },
                                        "order": {"type": "object"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Approved merchant projection",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "anyOf": [
                                            {"$ref": "#/components/schemas/" + k}
                                            for k in sorted(plan.schemas)
                                        ]
                                    }
                                }
                            },
                        },
                        "403": {"description": "Invalid or retired proof"},
                        "409": {"description": "Cannot project. Escalate to a person."},
                        "default": {"description": "No output"},
                    },
                }
            }
        },
        "components": {
            "schemas": plan.schemas,
            "securitySchemes": {"grant": {"type": "http", "scheme": "bearer"}},
        },
    }
