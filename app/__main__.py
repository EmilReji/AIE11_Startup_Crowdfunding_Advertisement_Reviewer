"""Run the Regulation Crowdfunding web app."""

import argparse
import os

import uvicorn

from .config import hosted


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    parser.add_argument(
        "--reload", action="store_true", help="Reload on Python changes"
    )
    args = parser.parse_args()
    if hosted() and args.reload:
        parser.error("Reload is for local development only")
    uvicorn.run(
        "app.api:app",
        host="0.0.0.0" if hosted() else "127.0.0.1",
        port=args.port,
        reload=args.reload,
        workers=1,
    )


if __name__ == "__main__":
    main()
