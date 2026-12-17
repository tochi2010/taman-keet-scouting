import pytest
from backend.config import settings
from backend.db import init_db

@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(settings,'database_url','sqlite:///'+str(tmp_path/'scout.db'))
    init_db()
