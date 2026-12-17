"""관제 서버만 실행 (실물 판단부가 따로 있을 때):

    python -m backend.server.main --port 8000
"""
import argparse

import uvicorn

from common.config import load_config

from .app import create_app


def main() -> None:
    ap = argparse.ArgumentParser(description="FS-C 관제 서버")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    app = create_app(load_config())
    print(f"[정보] 관제 서버: http://127.0.0.1:{a.port}/docs  (처음 로그인: admin / flare1234)")
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
