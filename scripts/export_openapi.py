"""Write the OpenAPI document of the API to a file (CI compares it with docs/openapi.json)."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from print_farm_os.api.app import create_app
from print_farm_os.config import Settings
from print_farm_os.secrets import MemorySecretStore


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/openapi.json")
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(
            Settings(data_dir=Path(tmp), secret_backend="memory", connect_printers=False),
            secrets=MemorySecretStore(),
        )
        app.state.pfos.db.dispose()
        out.write_text(json.dumps(app.openapi(), indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
