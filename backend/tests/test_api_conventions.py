import re

import pytest

from app.main import app

SNAKE_CASE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def check_schema_fields(node, location):
    if isinstance(node, list):
        for index, value in enumerate(node):
            check_schema_fields(value, f"{location}[{index}]")
    elif isinstance(node, dict):
        for key, value in node.items():
            if key == "properties":
                for field_name in value:
                    assert SNAKE_CASE.fullmatch(field_name), f"{location}: {field_name}"
            if key not in {"example", "examples", "default", "enum"}:
                check_schema_fields(value, f"{location}.{key}")


@pytest.mark.contract
def test_openapi_follows_shared_api_conventions():
    spec = app.openapi()
    for path, operations in spec["paths"].items():
        if path == "/api/health":
            # Existing operational endpoint used by Compose and the homepage.
            continue
        assert path.startswith("/api/v1/"), f"Missing /api/v1 prefix: {path}"
        for parameter in re.findall(r"\{([^}]+)\}", path):
            assert SNAKE_CASE.fullmatch(parameter), f"{path}: {parameter}"
        for method, operation in operations.items():
            if method not in HTTP_METHODS:
                continue
            for parameter in operations.get("parameters", []) + operation.get("parameters", []):
                if parameter.get("in") in {"query", "path"}:
                    assert SNAKE_CASE.fullmatch(parameter["name"]), f"{method} {path}: {parameter}"
    check_schema_fields(spec["paths"], "paths")
    check_schema_fields(spec.get("components", {}).get("schemas", {}), "schemas")
