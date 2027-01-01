import json
import os

import psycopg
import pytest

BASE = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL", "postgresql://golden:golden@localhost:55432/golden")
os.environ["DATABASE_URL"] = BASE.rsplit("/", 1)[0] + "/golden_test"
os.environ["PRIVACY_SECRET"] = "test-secret"
if not os.getenv("REAL_MODEL"):        # only test_hostile_text.py asks the real model
    os.environ["OPENAI_API_KEY"] = ""
os.environ["CITY_CONNECTIONS"] = json.dumps([{"name": "fake", "url": "http://city", "key": "fake-key"}])


@pytest.fixture(scope="session")
def database():
    """A separate database, made new for each test session."""
    with psycopg.connect(BASE, autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS golden_test WITH (FORCE)")
        conn.execute("CREATE DATABASE golden_test")
