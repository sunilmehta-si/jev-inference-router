"""python -m jev_router          run the router
python -m jev_router check    check the configuration and leave"""

import math
import sys

import uvicorn

from .app import create_app
from .config import ConfigError, Settings


def main(args):
    if args not in ([], ["check"]):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        settings = Settings.from_env()
    except ConfigError as problem:
        print(f"Configuration: {problem}", file=sys.stderr)
        return 1
    if args:
        print(f"Configuration is valid, {settings.mode} mode")
        return 0
    # One worker: the limits, the cache and the budget are this process's own.
    app = create_app(settings)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        workers=1,
        access_log=False,
        # On SIGTERM answers in progress are finished, and none can take longer than this.
        timeout_graceful_shutdown=math.ceil(settings.request_timeout),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
