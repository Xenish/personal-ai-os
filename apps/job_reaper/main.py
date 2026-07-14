import asyncio

from personal_ai_os.application.services.jobs import JobLeasingService
from personal_ai_os.persistence.db import DatabaseSessionFactory
from personal_ai_os.settings import Settings


async def _main() -> None:
    settings = Settings()
    db_factory = DatabaseSessionFactory(settings.database_url)
    try:
        async with db_factory.session() as session:
            service = JobLeasingService(session=session, settings=settings)
            await service.recover_expired_attempts()
    finally:
        await db_factory.engine.dispose()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
