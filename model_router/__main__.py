import argparse
from pathlib import Path

import uvicorn

from .app import create_app
from .config import load_config


def main() -> None:
    parser = argparse.ArgumentParser(description="Route stable aliases to OpenAI-compatible models")
    parser.add_argument(
        "--config", default="~/.config/model-router/model_router.yaml", help="Router YAML path"
    )
    args = parser.parse_args()
    config = load_config(Path(args.config).expanduser())
    uvicorn.run(create_app(config), host=config.server.host, port=config.server.port)


if __name__ == "__main__":
    main()
