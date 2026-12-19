"""Run the API with uvicorn: `python -m delever_visitors.api`.

Host and port come from `DELEVER_VISITORS_API_HOST` / `_API_PORT`. The server
runs on `core.async_runner.run_async`, which selects an event loop that
psycopg supports on Windows as well as on Linux/WSL. uvicorn's own logging
configuration is disabled so its records use the application format.
"""

import uvicorn

from delever_visitors.api.app import create_app
from delever_visitors.core.async_runner import run_async
from delever_visitors.core.settings import default_env_file, load_settings


def main() -> None:
    settings = load_settings(env_file=default_env_file())
    config = uvicorn.Config(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        log_config=None,
    )
    run_async(uvicorn.Server(config).serve())


if __name__ == "__main__":
    main()
