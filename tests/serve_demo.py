import tempfile

import uvicorn

from financial_research.api import create_app
from financial_research.config import Settings

if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="financial-research-test-") as directory:
        uvicorn.run(
            create_app(Settings(demo_mode=True, sqlite_path=f"{directory}/runs.db")),
            host="127.0.0.1",
            port=8000,
        )
