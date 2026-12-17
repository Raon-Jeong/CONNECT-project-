"""가상 시험대: 가상 세계 + 가상 카메라 + 가상 Pico + (진짜) 판단부를 한 줄로 이어 돌립니다.

    rig = VirtualRig(seed=1)
    rig.du.command({"action": "start"})
    rig.world.add_fire(0.9, 0.6)
    rig.run(30)
    print(rig.events)
"""
from ai.detector import ColorDetector
from backend.rpi.decision import DecisionUnit
from backend.rpi.infer_client import LocalInfer
from common.config import load_config
from vision.homography import fit_homography

from .fake_pico import SimPicoLink
from .render import Renderer
from .world import World


def calibrate_from_markers(ren: Renderer):
    """실물의 '좌표 맞춤'과 같은 절차: 바닥 기준점을 화면에서 찍어 변환을 구합니다."""
    H, H_ir = {}, {}
    floor = ren.floor_markers()
    for cam in ren.cams:
        px = ren.marker_pixels(cam)
        H[cam] = fit_homography(px, floor)                                   # 화면 → 바닥
        H_ir[cam] = fit_homography(ren.marker_pixels(cam, thermal=True), px)  # 열화상 칸 → 화면
    return H, H_ir


class VirtualRig:
    def __init__(self, cfg: dict | None = None, seed: int = 0, detector=None, bias_deg: float = 2.5,
                 dt: float = 0.1, calib: dict | None = None):
        self.cfg = cfg or load_config()
        self.world = World(self.cfg, seed, bias_deg)
        self.ren = Renderer(self.world, self.cfg, seed + 1)
        self.link = SimPicoLink(self.world)
        self.link.start()
        self.det = detector or ColorDetector()
        self.switches = []       # 추론 위치 전환 기록 (가상 시각, 새 위치)
        self.infer = LocalInfer(self.det, self.cfg, clock=lambda: self.world.t,
                                on_switch=lambda mode, why: self.switches.append((round(self.world.t, 2), mode)))
        self.H, self.H_ir = calibrate_from_markers(self.ren)
        self.events, self.alerts, self.tests = [], [], []
        self.du = DecisionUnit(self.cfg, self.H, self.H_ir, calib,
                               on_event=self.events.append,
                               on_alert=lambda k, m, **kw: self.alerts.append((round(self.world.t, 2), k, m)),
                               on_test=self.tests.append)
        self.dt, self.sub = dt, 5
        self.frames, self.thermals, self.dets = {}, {}, {}
        self.trace = []          # (시각, 상태) 변화 기록
        self.send_to_pico = True  # False 로 두면 판단부가 멈춘 상황(명령·ping 끊김)을 흉내

    def step(self) -> None:
        for _ in range(self.sub):
            self.world.step(self.dt / self.sub)
            self.link.tick()
        self.ren.tick()
        self.frames = {c: self.ren.rgb(c) for c in self.ren.cams}
        self.thermals = {c: self.ren.thermal(c) for c in self.ren.cams}
        self.dets = self.infer.detect_all(self.frames)   # rig.infer.cloud_ok = False → 클라우드 두절 흉내
        prev = self.du.state
        msgs = self.du.step(self.world.t, self.frames, self.thermals, self.dets, self.link.tel, self.link.poll_replies())
        if self.du.state != prev or not self.trace:
            self.trace.append((round(self.world.t, 2), self.du.state))
        if self.send_to_pico:
            for m in (msgs or [{"t": "ping"}]):
                self.link.submit(m)

    def run(self, seconds: float, until=None) -> float:
        """seconds 초 동안(또는 until() 이 참이 될 때까지) 돌리고 지난 가상 시간을 돌려줍니다."""
        t0 = self.world.t
        while self.world.t - t0 < seconds:
            self.step()
            if until and until():
                break
        return self.world.t - t0
