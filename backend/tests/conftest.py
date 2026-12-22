import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent / "ingestion" / "fixtures"


@pytest.fixture
def load_fixture() -> Any:
    def _load(name: str) -> dict[str, Any]:
        return json.loads((FIXTURES / name).read_text(encoding="utf-8"))

    return _load
