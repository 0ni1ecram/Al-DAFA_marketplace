import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))

from database import AlDhafraDB  # noqa: E402
from seed_data import seed_if_empty  # noqa: E402
from visual_matcher import VisualMatcher  # noqa: E402


@pytest.fixture(scope="session")
def matcher():
    return VisualMatcher(use_clip=False)


@pytest.fixture
def db(tmp_path, matcher):
    database = AlDhafraDB(str(tmp_path / "test.db"))
    seed_if_empty(database, matcher)
    return database
