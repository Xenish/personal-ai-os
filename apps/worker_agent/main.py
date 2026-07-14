import asyncio
import signal

from personal_ai_os.settings import Settings
from personal_ai_os.worker.runtime import WorkerRuntime


async def _main() -> None:
    settings = Settings()
    runtime = WorkerRuntime(settings=settings)
    loop = asyncio.get_running_loop()

    def _request_shutdown() -> None:
        runtime.request_shutdown()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_shutdown)
        except NotImplementedError:
            pass
    await runtime.run()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
