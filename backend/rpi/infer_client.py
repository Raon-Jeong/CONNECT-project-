"""추론 위치 전환 (요구사항 FR-AI-009, FR-SN-003).

기본은 클라우드 추론. 0.5초마다 응답을 확인(heartbeat)해 4회 연속 실패하면 장치 안 Jetson 으로 바꾸고,
클라우드가 10초 동안 계속 정상이면 돌아갑니다.
"""
import threading
import time

import cv2
import requests

from common.schemas import Detection


class Failover:
    """전환 규칙만 담은 작은 계산기(시계를 밖에서 넣어 주므로 그대로 시험 가능)."""

    def __init__(self, fail_count: int = 4, recover_sec: float = 10.0):
        self.fail_count, self.recover_sec = fail_count, recover_sec
        self.mode = "CLOUD"
        self.fails = 0
        self.ok_since = None

    def report(self, ok: bool, now: float) -> str | None:
        """heartbeat 결과 1회를 알려 줍니다. 전환이 일어나면 새 위치("EDGE"/"CLOUD")를 돌려줍니다."""
        if self.mode == "CLOUD":
            self.fails = 0 if ok else self.fails + 1
            if self.fails >= self.fail_count:
                self.mode, self.ok_since = "EDGE", None
                return "EDGE"
        else:
            if not ok:
                self.ok_since = None
            else:
                if self.ok_since is None:
                    self.ok_since = now
                if now - self.ok_since >= self.recover_sec:
                    self.mode, self.fails = "CLOUD", 0
                    return "CLOUD"
        return None


class InferClient:
    def __init__(self, cfg: dict, on_switch=None):
        n, f = cfg["network"], cfg["failover"]
        self.urls = {"CLOUD": n["cloud_infer_url"].rstrip("/"), "EDGE": n["edge_infer_url"].rstrip("/")}
        self.period = float(f["hb_period_sec"])
        self.fo = Failover(int(f["hb_fail_count"]), float(f["recover_sec"]))
        self.on_switch = on_switch or (lambda mode, why: None)
        self.sess = requests.Session()
        self.latency_ms = 0.0
        self.hb_ok = False
        self.last_switch = None
        self._run = False

    @property
    def mode(self) -> str:
        return self.fo.mode

    def start(self) -> None:
        self._run = True
        threading.Thread(target=self._heartbeat, daemon=True).start()

    def stop(self) -> None:
        self._run = False

    def _heartbeat(self) -> None:
        hb = requests.Session()
        while self._run:
            t0 = time.monotonic()
            try:
                ok = hb.get(self.urls["CLOUD"] + "/health", timeout=self.period).status_code == 200
            except requests.RequestException:
                ok = False
            self.hb_ok = ok
            new = self.fo.report(ok, time.monotonic())
            if new:
                self.last_switch = time.time()
                self.on_switch(new, "클라우드 응답 4회 연속 없음" if new == "EDGE" else "클라우드 10초 연속 정상")
            time.sleep(max(0.0, self.period - (time.monotonic() - t0)))

    def detect_all(self, frames: dict) -> dict:
        """카메라별 영상 → 검출 결과. 실패하면 빈 목록(그 프레임은 '검출 없음')."""
        out = {}
        url = self.urls[self.mode] + "/infer"
        for cam, img in frames.items():
            ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
            t0 = time.monotonic()
            try:
                r = self.sess.post(url, params={"cam": cam}, data=jpg.tobytes(),
                                   headers={"Content-Type": "image/jpeg"}, timeout=1.0)
                out[cam] = [Detection.from_dict(d) for d in r.json()["dets"]]
                self.latency_ms = (time.monotonic() - t0) * 1000
            except (requests.RequestException, ValueError, KeyError):
                out[cam] = []
        return out

    def info(self) -> dict:
        return {"mode": self.mode, "hb_ok": self.hb_ok, "latency_ms": round(self.latency_ms, 1),
                "last_switch": self.last_switch}


class LocalInfer:
    """가상·개발용: 같은 프로그램 안의 검출기를 직접 부릅니다. cloud_ok 를 False 로 바꾸면 전환 규칙이 그대로 돕니다."""

    def __init__(self, detector, cfg: dict, on_switch=None, clock=time.monotonic):
        f = cfg["failover"]
        self.det = detector
        self.fo = Failover(int(f["hb_fail_count"]), float(f["recover_sec"]))
        self.period = float(f["hb_period_sec"])
        self.on_switch = on_switch or (lambda mode, why: None)
        self.clock = clock
        self.cloud_ok = True
        self.edge_ok = True
        self._t_hb = -1e9
        self.latency_ms = 0.0
        self.last_switch = None

    @property
    def mode(self) -> str:
        return self.fo.mode

    def detect_all(self, frames: dict) -> dict:
        now = self.clock()
        if now - self._t_hb >= self.period:
            self._t_hb = now
            new = self.fo.report(self.cloud_ok, now)
            if new:
                self.last_switch = time.time()
                self.on_switch(new, "클라우드 응답 4회 연속 없음" if new == "EDGE" else "클라우드 10초 연속 정상")
        alive = self.cloud_ok if self.mode == "CLOUD" else self.edge_ok
        t0 = time.perf_counter()
        out = {cam: (self.det.detect(img) if alive else []) for cam, img in frames.items()}
        self.latency_ms = (time.perf_counter() - t0) * 1000
        return out

    def info(self) -> dict:
        return {"mode": self.mode, "hb_ok": self.cloud_ok, "latency_ms": round(self.latency_ms, 1),
                "last_switch": self.last_switch}
