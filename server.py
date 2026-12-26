import argparse
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from app.api.routes import app
from app.core import config, logging


def main():
    load_dotenv(Path(__file__).with_name(".env"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=config.port, default=config.configured_port())
    args = parser.parse_args()
    logging.configure()
    uvicorn.run(app, host=config.HOST, port=args.port, workers=1,
                access_log=False, proxy_headers=False, log_level="warning")


if __name__ == "__main__":
    main()
