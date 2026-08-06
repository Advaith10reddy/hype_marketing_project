"""Write the OpenAPI schema to a file.

`packages/api-client` generates the frontend's typed client from this, so the committed
`services/api/openapi.json` is what keeps the two sides in sync. CI regenerates it and fails if the
committed copy is stale.

    python -m app.scripts.dump_openapi [output_path]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.main import create_app


def main() -> None:
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("openapi.json")
    schema = create_app().openapi()
    output.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {output}")


if __name__ == "__main__":
    main()
