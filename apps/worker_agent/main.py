import asyncio

from personal_ai_os.settings import Settings
from personal_ai_os.worker.runtime import WorkerRuntime


async def _main() -> None:
    settings = Settings()
    runtime = WorkerRuntime(settings=settings)
    await runtime.run()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
