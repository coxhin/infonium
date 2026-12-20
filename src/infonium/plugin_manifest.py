"""The public declaration accompanying a connector that uses the v1 HTTP API."""

import json
import sys
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

# Some schema validators let the $ anchor match just before a final line break.
ClientId = Annotated[
    str,
    Field(
        pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$",
        json_schema_extra={"not": {"pattern": "[^a-z0-9._-]"}},
    ),
]
ClientName = Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]
PluginScope = Literal["items:submit", "items:read", "digests:write"]
MANIFEST_LIMIT = 65536


class ConnectorManifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    protocol_version: Literal[1]
    kind: Literal["connector"]
    id: ClientId
    name: ClientName
    version: Annotated[
        str,
        Field(
            pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$",
            json_schema_extra={"not": {"pattern": "[^0-9.]"}},
        ),
    ]
    client_id: ClientId
    scopes: Annotated[
        list[PluginScope], Field(min_length=1, json_schema_extra={"uniqueItems": True})
    ]

    @field_validator("protocol_version", mode="before")
    @classmethod
    def integer_version(cls, value: object) -> object:
        if type(value) is float and value == 1:
            return 1
        if type(value) is not int:
            raise ValueError("protocol_version must be an integer")
        return value

    @field_validator("scopes")
    @classmethod
    def distinct_scopes(cls, scopes: list[PluginScope]) -> list[PluginScope]:
        if len(scopes) != len(set(scopes)):
            raise ValueError("a scope can be listed only once")
        return scopes


def unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    # Consumers of a public declaration must agree on the identity and scopes it requests.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("a manifest contains each field only once")
    return result


def read_manifest(path: Path) -> ConnectorManifest:
    if not path.is_file():
        raise ValueError("the manifest must be a regular file")
    with path.open("rb") as stream:
        data = stream.read(MANIFEST_LIMIT + 1)
    if len(data) > MANIFEST_LIMIT:
        raise ValueError(f"the manifest exceeds {MANIFEST_LIMIT} bytes")
    fields = json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)
    return ConnectorManifest.model_validate(fields)


def check(path: Path) -> None:
    path = path / "plugin.json" if path.is_dir() else path
    try:
        manifest = read_manifest(path)
    except ValidationError as invalid:
        for error in invalid.errors(include_input=False):
            field = ".".join(map(str, error["loc"])) or "manifest"
            print(f"{path}: {field}: {error['msg']}", file=sys.stderr)
        raise SystemExit(1) from invalid
    except (ValueError, OSError, RecursionError) as invalid_file:
        print(f"{path}: {invalid_file}", file=sys.stderr)
        raise SystemExit(1) from invalid_file
    print(f"{manifest.id}: valid v1 connector manifest")


def main() -> None:
    schema = ConnectorManifest.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    print(json.dumps(schema, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
