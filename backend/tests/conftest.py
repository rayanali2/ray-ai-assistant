import os
import uuid
from collections.abc import AsyncIterator

TEST_TOKEN = "test-token"
TEST_DATABASE = "ray_test"


# This block runs before any ``ray`` import. Importing ``ray.main`` builds the app and
# caches Settings, so setting the URL afterwards leaves the suite pointed at whatever
# .env names, and the suite drops every table.
def _from_env_file(key: str) -> str | None:
    """A worktree's own .env can name its test database, so parallel checkouts never share one."""
    path = os.path.join(os.path.dirname(__file__), "..", "..", ".env")
    try:
        with open(path) as env:
            for line in env:
                name, sep, value = line.strip().partition("=")
                if sep and name == key:
                    return value.strip().strip('"')
    except OSError:
        pass
    return None


os.environ.setdefault("RAY_TEST_DATABASE_URL", _from_env_file("RAY_TEST_DATABASE_URL") or "")
if not os.environ["RAY_TEST_DATABASE_URL"]:
    del os.environ["RAY_TEST_DATABASE_URL"]
os.environ["RAY_DATABASE_URL"] = os.environ.get(
    "RAY_TEST_DATABASE_URL", f"postgresql+asyncpg://ray:ray@localhost:5433/{TEST_DATABASE}"
)
if _worker := os.environ.get("PYTEST_XDIST_WORKER"):
    # Tests run side by side truncate the same tables, so each process has its own database.
    _base, _, _name = os.environ["RAY_DATABASE_URL"].rpartition("/")
    os.environ["RAY_DATABASE_URL"] = f"{_base}/{_name.removesuffix('_test')}_{_worker}_test"
os.environ["RAY_API_TOKEN"] = TEST_TOKEN
# "auto" would find the CLIs signed in on a developer's machine and spend real allowance.
os.environ["RAY_ORCHESTRATION"] = "fixed"
os.environ["RAY_LLM_PROVIDER"] = "mock"
os.environ["RAY_LLM_FALLBACK_PROVIDER"] = ""
os.environ["RAY_OBSIDIAN_VAULT"] = ""
os.environ["RAY_PROJECT_ROOTS"] = ""
os.environ["RAY_STT_BACKEND"] = "browser"
os.environ["RAY_TTS_BACKEND"] = "browser"
os.environ["RAY_VOICE_MODELS_DIR"] = "/nonexistent"  # a developer may have voices installed
# No test may reach an account that is signed in on this machine.
for _cli in ("CLAUDE", "CODEX", "GROK", "DEVIN", "ANTIGRAVITY"):
    os.environ[f"RAY_{_cli}_CLI_BINARY"] = f"no-{_cli.lower()}-in-tests"
os.environ["RAY_FIRSTMATE_DIR"] = ""
os.environ["RAY_CLAUDE_PROFILES"] = ""
# Hashed embeddings: deterministic, no torch, no download. The suite tests the
# retrieval *policy*, which must not depend on a 90 MB model (ADR-0016).
os.environ.setdefault("RAY_EMBEDDING_BACKEND", "hashing")
# Extraction is exercised with scripted providers in the tests that care; leaving it
# on globally would fire a background model call from every chat test.
os.environ.setdefault("RAY_MEMORY_EXTRACTION_ENABLED", "false")

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from ray.config import get_settings
from ray.db.base import Base
from ray.db.models import User
from ray.db.session import get_engine, get_sessionmaker
from ray.main import create_app


@pytest.fixture(autouse=True)
def _no_outside_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may run peekaboo, the browser, `open` or anything else for real: it would
    move the mouse, open a window or read the owner's data. A test that needs a command
    gives ``command.run`` its own stand-in."""

    async def refuse(argv: list[str], **_: object) -> object:
        raise AssertionError(f"A test tried to run a real command: {argv}")

    monkeypatch.setattr("ray.integrations.command.run", refuse)


@pytest.fixture(scope="session", autouse=True)
def _settings() -> None:
    # Ensure any .env value loaded during module import is discarded.
    get_settings.cache_clear()
    get_settings()


def _require_test_database(url: str) -> None:
    """Refuse destructive setup unless the resolved database is a test database."""
    name = url.rpartition("/")[2].partition("?")[0]
    if not name.endswith("_test"):
        pytest.exit(f"Refusing to run: tests resolved to database {name!r}, not *_test.", 2)


async def _ensure_test_database() -> None:
    """Create the test database if it does not exist.

    Tests must never run against the development database — they drop tables.
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    url = get_settings().database_url
    admin_url, _, test_db = url.rpartition("/")
    admin = create_async_engine(f"{admin_url}/postgres", isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": test_db}
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{test_db}"'))
            # A test database that is lost in a crash is made again, so it need not wait for disk.
            await conn.execute(text(f'ALTER DATABASE "{test_db}" SET synchronous_commit = off'))
    finally:
        await admin.dispose()


@pytest.fixture(scope="session")
async def _schema() -> AsyncIterator[None]:
    await _ensure_test_database()
    engine = get_engine()
    _require_test_database(str(engine.url))
    async with engine.begin() as conn:
        from sqlalchemy import text

        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture(autouse=True)
async def _clean(_schema: None) -> None:
    """Truncate between tests so each one starts from an empty database."""
    from sqlalchemy import text

    # Deleting from tables that are mostly empty is far quicker than truncating all of them.
    clear = " ".join(f'DELETE FROM "{t.name}";' for t in reversed(Base.metadata.sorted_tables))
    _require_test_database(str(get_engine().url))
    async with get_engine().begin() as conn:
        await conn.execute(text(f"DO $$ BEGIN {clear} END $$"))


@pytest.fixture
async def session(_schema: None) -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session


@pytest.fixture
async def user(session: AsyncSession) -> User:
    user = User(name="Test User", email="test@example.com", preferences={}, settings={})
    session.add(user)
    await session.commit()
    return user


@pytest.fixture
async def client(_schema: None) -> AsyncIterator[AsyncClient]:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def auth_client(client: AsyncClient, user: User) -> AsyncClient:
    """A client that is authenticated and has a seeded user to resolve to."""
    client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
    return client


@pytest.fixture
def user_id(user: User) -> uuid.UUID:
    return user.id


@pytest.fixture(autouse=True)
def _conversation_stays_with_the_test_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real defaults send conversation to a signed-in account. A test must never reach
    one, so it keeps the provider it set up. Tests about the defaults read them directly."""
    from ray.domain import work

    real = work._default_routes
    monkeypatch.setattr(
        work,
        "_default_routes",
        lambda: {k: v for k, v in real().items() if k not in ("chat", "act")},
    )
    monkeypatch.setattr(work, "REAL_DEFAULT_ROUTES", real, raising=False)
