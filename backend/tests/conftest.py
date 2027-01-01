import os

os.environ.setdefault("DATABASE_URL", "postgresql://golden:golden@localhost:55432/golden")
os.environ.setdefault("PRIVACY_SECRET", "test-secret")
