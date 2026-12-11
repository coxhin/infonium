import argparse
import json
import sys

from fastapi.openapi.utils import get_openapi

from infonium.api import app, connector_api


def main() -> None:
    parser = argparse.ArgumentParser(description="Print infonium's OpenAPI contract.")
    parser.add_argument("--connectors", action="store_true", help="only the external connector API")
    if parser.parse_args().connectors:
        schema = get_openapi(
            title="infonium connector API", version="1", routes=connector_api.routes
        )
    else:
        schema = app.openapi()
    json.dump(schema, sys.stdout, indent=2, sort_keys=True, ensure_ascii=False)
    sys.stdout.write("\n")
