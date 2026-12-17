"""판단부 실행 (Raspberry Pi 5 에서, 연습은 내 PC 에서):

    python -m backend.rpi.main                      # 실물: 카메라·열화상·Pico·서버 모두 실제
    python -m backend.rpi.main --local-infer color  # 추론 서버 없이 이 보드에서 직접(색상 검출기)
    python -m backend.rpi.main --no-pico            # Pico 없이(가상 Pico) 영상·판단만 확인
    python -m backend.rpi.main --sim --fire-every 40    # 가상 카메라·가상 Pico + 진짜 추론 서버·관제 서버 (2단계 S/W 연결 시험)
    python -m backend.rpi.main --default-h --no-pico    # 좌표 맞춤 전 임시 변환으로(영상 파일 입력 시험)

필요한 것: config/local.yaml 의 카메라 rtsp 주소, data/calib/H_C1.json 등 좌표 맞춤 파일
"""
import argparse
import random
import time

import numpy as np

from common.config import DATA_DIR, load_config
from vision import thermal as th
from vision.calib import load_calib
from vision.homography import load_h

from .decision import DecisionUnit
from .infer_client import InferClient, LocalInfer
from .runner import Runner
from .sources import RtspCamera, ThermalReceiver
from .uplink import Outbox, Uplink, http_sender


def load_calibration(cfg: dict, default_h: bool = False):
    """좌표 맞춤 파일을 읽습니다. 없으면 어떻게 만드는지 알려 주고 멈춥니다."""
    H, H_ir, calib = {}, {}, {}
    w, h = cfg["image"]["width"], cfg["image"]["height"]
    W, D = cfg["site"]["room"]["width"], cfg["site"]["room"]["depth"]
    for cam in cfg["cameras"]:
        H[cam] = load_h(DATA_DIR / "calib" / f"H_{cam}.json")
        if H[cam] is None and default_h:
            print(f"[주의] {cam}: 좌표 맞춤 파일이 없어 임시 변환을 씁니다(화면 전체 = 바닥 전체로 가정). 조준 좌표는 믿을 수 없습니다.")
            H[cam] = np.array([[W / w, 0, 0], [0, -D / h, D], [0, 0, 1]], dtype=np.float64)
        if H[cam] is None:
            raise SystemExit(f"[멈춤] {cam} 의 좌표 맞춤 파일(data/calib/H_{cam}.json)이 없습니다.\n"
                             f"       먼저 실행: python -m vision.click_calib --cam {cam}")
        hir = load_h(DATA_DIR / "calib" / f"Hir_{cam}.json")
        if hir is None:
            print(f"[주의] {cam} 열화상 정합 파일이 없어 임시 변환(크기만 맞춤)을 씁니다. python -m vision.click_calib --cam {cam} --thermal")
            hir = th.default_h_ir2rgb(w, h)
        H_ir[cam] = hir
    for n in cfg["nozzles"]:
        calib[n] = load_calib(DATA_DIR / "calib" / f"shots_{n}.csv")
        print(f"[정보] 노즐 {n}: " + (f"보정 회귀 사용(기록 {calib[n].n}줄, 오차 {calib[n].rmse_deg:.2f}도)" if calib[n] else "보정 기록 없음 → 기하 계산 사용"))
    return H, H_ir, calib


def main() -> None:
    ap = argparse.ArgumentParser(description="FS-C 판단부")
    ap.add_argument("--local-infer", default=None, metavar="가중치", help="추론 서버 대신 이 보드에서 직접 추론 (color 또는 best.pt)")
    ap.add_argument("--no-pico", action="store_true", help="Pico 없이 가상 Pico 로")
    ap.add_argument("--autostart", action="store_true", help="켜자마자 감시 시작(기본은 Web 에서 '운전 시작')")
    ap.add_argument("--sim", action="store_true", help="가상 카메라·가상 열화상·가상 Pico 사용(추론 서버·관제 서버는 진짜)")
    ap.add_argument("--fire-every", type=float, default=0.0, metavar="초", help="--sim 일 때 이 간격으로 가상 화재를 냄")
    ap.add_argument("--default-h", action="store_true", help="좌표 맞춤 파일이 없으면 임시 변환 사용")
    ap.add_argument("--mirror-pico", default=None, metavar="포트", nargs="?", const="auto",
                    help="--sim 과 함께: 같은 명령을 실물 Pico 에도 보냄(건식. 서보만 실제로 움직임)")
    a = ap.parse_args()
    cfg = load_config()
    W, Hh = cfg["image"]["width"], cfg["image"]["height"]
    world = ren = None
    t0 = time.monotonic()
    if a.sim:
        from sim.harness import calibrate_from_markers
        from sim.render import Renderer
        from sim.world import World
        world = World(cfg, seed=5)
        ren = Renderer(world, cfg, 6)
        H, H_ir = calibrate_from_markers(ren)
        calib, cams, ths = {}, {}, {}
        print("[정보] 가상 카메라·가상 Pico 로 실행합니다(--sim).")
    else:
        H, H_ir, calib = load_calibration(cfg, a.default_h)
        cams, ths = {}, {}
        for name, c in cfg["cameras"].items():
            if c.get("rtsp"):
                cams[name] = RtspCamera(name, c["rtsp"], W, Hh)
            ths[name] = ThermalReceiver(int(c["thermal_port"]))
        if not cams:
            raise SystemExit("[멈춤] config/local.yaml 의 cameras.C1.rtsp 에 카메라 주소를 적어 주세요.")

    if a.sim:
        from sim.fake_pico import SimPicoLink
        link = SimPicoLink(world)
        if a.mirror_pico:
            from .pico_link import MirrorLink, PicoLink
            link = MirrorLink(link, PicoLink(None if a.mirror_pico == "auto" else a.mirror_pico))
        nxt = {"fire": a.fire_every}
        rnd = random.Random(1)

        def pre():
            target = time.monotonic() - t0
            while world.t < target:
                world.step(0.02)
                link.tick()
            ren.tick()
            if a.fire_every and world.t >= nxt["fire"]:
                nxt["fire"] = world.t + a.fire_every
                world.fires[:] = [f for f in world.fires if f.burning]
                world.add_fire(rnd.uniform(0.35, 1.15), rnd.uniform(0.35, 1.15))
                print(f"[가상] {world.t:.0f}초: 가상 화재 발생")
    elif a.no_pico:
        from sim.fake_pico import SimPicoLink
        from sim.world import World
        world = World(cfg)
        link = SimPicoLink(world)

        def pre():
            world.step(max(0.0, (time.monotonic() - t0) - world.t))
    else:
        from .pico_link import PicoLink
        link = PicoLink(cfg["network"]["pico_port"] or None)
        pre = None
    try:
        info = link.start()
    except RuntimeError as e:
        raise SystemExit(f"[멈춤] {e}")
    print("[정보] Pico 연결:", info)

    if a.local_infer:
        from ai.detector import load_detector
        infer = LocalInfer(load_detector(a.local_infer), cfg)
    else:
        infer = InferClient(cfg)
        infer.start()

    send, send_frame = http_sender(cfg["network"]["server_url"])
    uplink = Uplink(send, Outbox(DATA_DIR / "rpi_outbox.db"), send_frame)
    du = DecisionUnit(cfg, H, H_ir, calib)

    def read_inputs():
        if a.sim:
            return {c: ren.rgb(c) for c in ren.cams}, {c: ren.thermal(c) for c in ren.cams}
        frames = {n: c.read() for n, c in cams.items() if c.read() is not None and c.age() < 2.0}
        return frames, {n: t.read() for n, t in ths.items()}

    clock = (lambda: world.t) if a.sim else time.monotonic
    runner = Runner(cfg, du, link, read_inputs, infer, uplink, clock=clock, pre_step=pre)
    if a.autostart:
        du.command({"action": "start"})
    period = 1.0 / float(cfg["image"]["fps"])
    print(f"[정보] 판단부 시작 — {cfg['image']['fps']} FPS 목표. 멈추려면 Ctrl+C")
    try:
        while True:
            t = time.monotonic()
            runner.step()
            time.sleep(max(0.0, period - (time.monotonic() - t)))
    except KeyboardInterrupt:
        link.submit({"t": "stop"})
        link.close()
        print("\n[정보] 판단부를 멈췄습니다.")


if __name__ == "__main__":
    main()
