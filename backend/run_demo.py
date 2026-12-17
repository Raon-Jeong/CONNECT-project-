"""데모 실행: 관제 서버 + 가상 장치(가상 세계·가상 카메라·가상 Pico·진짜 판단부)를 한 번에 켭니다.
실물이 하나도 없어도 화면에서 '불 → 확정 → 조준 → 분사 → 소멸 → 종료 → 이력 저장'을 볼 수 있습니다.

    python -m backend.run_demo               # 서버 http://127.0.0.1:8000
    python -m backend.run_demo --fire        # 켜고 5초 뒤 가상 화재 1건 자동 발생
"""
import argparse
import threading
import time
from pathlib import Path

import uvicorn

from ai.detector import ColorDetector
from common.config import DATA_DIR, load_config
from sim.fake_pico import SimPicoLink
from sim.harness import calibrate_from_markers
from sim.render import Renderer
from sim.world import World

from .rpi.decision import DecisionUnit
from .rpi.infer_client import LocalInfer
from .rpi.runner import Runner
from .rpi.uplink import Outbox, Uplink
from .server.app import create_app


class DemoDevice:
    """가상 장치. 화면의 '가상 시험 조작'에서 불을 내거나 통신·전원을 끊을 수 있습니다."""

    def __init__(self, cfg: dict, seed: int = 3):
        self.cfg = cfg
        self.world = World(cfg, seed)
        self.ren = Renderer(self.world, cfg, seed + 1)
        self.link = SimPicoLink(self.world)
        self.link.start()
        self.infer = LocalInfer(ColorDetector(), cfg, clock=lambda: self.world.t)
        H, H_ir = calibrate_from_markers(self.ren)
        self.du = DecisionUnit(cfg, H, H_ir)
        self.dt = 1.0 / float(cfg["image"]["fps"])
        self.lock = threading.Lock()
        self.runner = None

    def attach(self, hub, outbox_path=None) -> None:
        up = Uplink(hub.sync, Outbox(outbox_path or DATA_DIR / "demo_outbox.db"), hub.put_frame)
        self.runner = Runner(self.cfg, self.du, self.link, self._read, self.infer, up,
                             clock=lambda: self.world.t, pre_step=self._physics)
        self.runner.extra = {"demo": True}

    def _physics(self) -> None:
        for _ in range(5):
            self.world.step(self.dt / 5)
            self.link.tick()
        self.ren.tick()

    def _read(self):
        return ({c: self.ren.rgb(c) for c in self.ren.cams}, {c: self.ren.thermal(c) for c in self.ren.cams})

    def loop(self) -> None:
        while True:
            t = time.monotonic()
            with self.lock:
                self.runner.step()
            time.sleep(max(0.0, self.dt - (time.monotonic() - t)))

    # ---- 화면에서 조작
    def add_fire(self, x, y, kind="real") -> None:
        with self.lock:
            self.world.add_fire(x, y, kind)

    def clear_fires(self) -> None:
        with self.lock:
            self.world.fires.clear()

    def set(self, cloud_ok=None, ac=None, k1=None, level_l=None, **_) -> None:
        with self.lock:
            if cloud_ok is not None:
                self.infer.cloud_ok = bool(cloud_ok)
            if ac is not None:
                self.world.ac = bool(ac)
            if k1 is not None:
                self.world.k1 = bool(k1)
            if level_l is not None:
                self.world.level_l = float(level_l)

    def state(self) -> dict:
        w = self.world
        return {"cloud_ok": self.infer.cloud_ok, "ac": w.ac, "k1": w.k1, "level_l": round(w.level_l, 2),
                "fires": [{"x": f.x, "y": f.y, "kind": f.kind, "burning": f.burning} for f in w.fires]}


def build(cfg=None, db_path=None):
    cfg = cfg or load_config()
    dev = DemoDevice(cfg)
    app = create_app(cfg, db_path=db_path, sim=dev)
    dev.attach(app.state.hub, Path(db_path).parent / "demo_outbox.db" if db_path else None)
    return app, dev


def main() -> None:
    ap = argparse.ArgumentParser(description="FS-C 데모(서버 + 가상 장치)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--fire", action="store_true", help="5초 뒤 가상 화재 1건")
    ap.add_argument("--autostart", action="store_true", help="켜자마자 감시 시작")
    a = ap.parse_args()
    app, dev = build()
    if a.autostart or a.fire:
        dev.du.command({"action": "start"})
    threading.Thread(target=dev.loop, daemon=True).start()
    if a.fire:
        threading.Timer(5.0, lambda: dev.add_fire(0.9, 0.6)).start()
    print("=" * 60)
    print(" FS-C 데모 실행 중 (서버 + 가상 장치)")
    print(f"  API 문서 : http://127.0.0.1:{a.port}/docs")
    print("  로그인   : admin / flare1234")
    print("  화면     : 다른 터미널에서  streamlit run frontend/app.py")
    print("  멈추기   : Ctrl + C")
    print("=" * 60)
    uvicorn.run(app, host="0.0.0.0", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
