from personal_ai_os.persistence.db import create_engine, probe_database
from personal_ai_os.settings import Settings


async def test_database_connectivity(settings: Settings) -> None:
    database_url = settings.database_url
    engine = create_engine(database_url)

    try:
        result = await probe_database(engine)
    finally:
        await engine.dispose()

    assert result == 1
