import json

import pytest

from backend.data_sync import load_db
from backend.paths import ROOT


@pytest.fixture(scope="session")
def db():
    return load_db()


@pytest.fixture
def fixture_json():
    def read(name):
        return json.loads((ROOT / "tests" / "fixtures" / name).read_bytes())

    return read
