"""추론 서버: 영상 1장을 받아 검출 결과를 돌려줍니다 (설계서 M2, 담당: 고은결).
클라우드 쪽 GPU PC 와 Jetson 양쪽에서 같은 프로그램을 돌립니다(가중치만 다름).

    python -m ai.infer_server --weights color --port 8100            # 모델 없이 시험(색상 검출기)
    python -m ai.infer_server --weights runs/fire_n/weights/best.pt --port 8100     # 클라우드 쪽 PC
    python -m ai.infer_server --weights best.engine --port 8101       # Jetson (TensorRT)

주소
  GET  /health            살아 있는지(heartbeat 가 0.5초마다 부름)
  POST /infer?cam=C1      본문 = JPEG. 응답 {"dets":[{cls,conf,x1,y1,x2,y2}], "ms": 처리시간, "model": 이름}
"""
import argparse
import time

import cv2
import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException, Request

from .detector import load_detector


def create_app(detector, extra=None) -> FastAPI:
    """extra: 불꽃 모델과 별도로 돌릴 검출기(예: 착수점 모델). 결과를 합쳐 돌려줍니다."""
    app = FastAPI(title="FS-C 추론 서버")
    stat = {"n": 0, "ms": 0.0}

    @app.get("/health")
    def health():
        return {"ok": True, "model": detector.name, "served": stat["n"], "avg_ms": round(stat["ms"], 1)}

    @app.post("/infer")
    async def infer(request: Request, cam: str = ""):
        img = cv2.imdecode(np.frombuffer(await request.body(), np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise HTTPException(400, "JPEG 영상을 읽지 못했습니다.")
        t = time.perf_counter()
        dets = detector.detect(img)
        if extra is not None:
            dets = dets + extra.detect(img)
        ms = (time.perf_counter() - t) * 1000
        stat["n"] += 1
        stat["ms"] = ms if stat["n"] == 1 else 0.9 * stat["ms"] + 0.1 * ms
        return {"dets": [d.to_dict() for d in dets], "ms": round(ms, 1), "model": detector.name, "cam": cam}

    return app


def main() -> None:
    ap = argparse.ArgumentParser(description="FS-C 추론 서버")
    ap.add_argument("--weights", default="color", help="color | best.pt | best.engine")
    ap.add_argument("--landing", default=None, help="착수점 모델 가중치(있으면 함께 추론)")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8100)
    a = ap.parse_args()
    det = load_detector(a.weights, conf=a.conf, imgsz=a.imgsz) if a.weights != "color" else load_detector("color")
    extra = load_detector(a.landing, conf=a.conf, imgsz=a.imgsz, classes={0: "landing"}) if a.landing else None
    print(f"[정보] 추론 서버 시작: 모델 = {det.name}, 주소 = http://127.0.0.1:{a.port}/health")
    uvicorn.run(create_app(det, extra), host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
