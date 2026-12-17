"""자동 테스트. 저장소 맨 위 폴더에서:  python -m pytest tests -q

통합 날에는 전원이 git pull 뒤 이 명령부터 실행합니다. 하나라도 실패하면 그 파트를 가장 먼저 고칩니다.
"""
import math
import time

import numpy as np
import pytest

from common import protocol
from common.config import load_config
from common.schemas import Detection

CFG = load_config()


# ------------------------------------------------------------------ 공통 약속
def test_config_matches_firmware_limits():
    """config/default.yaml 의 limits 와 펌웨어 설정이 같아야 합니다."""
    from sim.fake_pico import drive_config as dc
    lim = CFG["limits"]
    assert lim["cmd_ttl_ms"] == dc.CMD_TTL_MS
    assert lim["spray_max_ms"] == dc.SPRAY_MAX_MS
    assert lim["event_volume_l"] == dc.EVENT_VOLUME_L
    assert lim["link_lost_ms"] == dc.LINK_LOST_MS
    for name, n in CFG["nozzles"].items():
        f = dc.NOZZLES[n["id"]]
        assert (n["pan_min"], n["pan_max"], n["tilt_min"], n["tilt_max"]) == (f["pan_min"], f["pan_max"], f["tilt_min"], f["tilt_max"])


def test_protocol_roundtrip():
    m = protocol.make_cmd(1, 10.123, 30.0, 1, 1, 0.8, 3000)
    assert protocol.decode(protocol.encode(m)) == m
    assert protocol.decode(b"MicroPython v1.2 on ...") is None


# ------------------------------------------------------------------ vision (조찬웅)
def test_coverage_matches_design_doc():
    from vision.aiming import flow_to_speed, straight_range
    from vision.coverage import cover_radius
    L = straight_range(20.0)
    assert abs(L - 3.5) < 0.02                                   # 기획서: L ≈ 3.5 m
    assert abs(cover_radius(2.4, 3.5) - 2.55) < 0.02             # 천장 2.4 m → 2.55 m
    assert abs(cover_radius(2.7, 3.5) - 2.2) < 0.05              # 천장 2.7 m → 약 2.2 m
    assert abs(cover_radius(1.49, 3.5) - 2.1) < 0.05             # 시험 프레임 → 약 2.1 m (틸트 한계)
    assert abs(flow_to_speed(0.94, 1.0) - 20.0) < 0.2


def test_aim_then_landing_is_consistent():
    from vision.aiming import NozzleModel
    site = CFG["site"]
    for name, n in CFG["nozzles"].items():
        m = NozzleModel(name, n, site["nozzle_height"], site["orifice_mm"], CFG["flow"])
        for X, Y in ((0.4, 0.4), (0.75, 0.75), (1.1, 0.4), (0.4, 1.1), (1.1, 1.1)):
            a = m.aim(X, Y)
            assert a["reachable"]
            lx, ly = m.landing(a["pan"], a["tilt"], a["q"])
            assert math.hypot(lx - X, ly - Y) < 0.01


def test_homography_and_calibration_regression():
    from sim.harness import VirtualRig
    from vision.calib import fit_calib
    from vision.homography import pixel_to_floor, reprojection_error
    rig = VirtualRig(seed=0)
    for cam in rig.ren.cams:
        assert reprojection_error(rig.H[cam], rig.ren.marker_pixels(cam), rig.ren.floor_markers()) < 0.005
        u, v, _ = rig.ren.cams[cam].project(0.6, 0.9, 0.0)
        X, Y = pixel_to_floor(rig.H[cam], u, v)
        assert math.hypot(X - 0.6, Y - 0.9) < 0.01
    rows = [{"pan": 0.5 * x - y, "tilt": 20 * x + 3 * y * y, "land_x": x, "land_y": y} for x in (0.3, 0.7, 1.1) for y in (0.3, 0.7, 1.1)]
    m = fit_calib(rows)
    assert m.rmse_deg < 1e-6
    assert abs(m.predict(0.5, 0.5)[1] - (10 + 0.75)) < 1e-6


def test_thermal_overlap():
    from vision.thermal import check_overlap, default_h_ir2rgb
    t = np.full((24, 32), 22.0, np.float32)
    t[10:12, 15:17] = 250.0
    H = default_h_ir2rgb(640, 360)
    assert check_overlap((290, 140, 340, 190), t, H)["hot"]
    assert not check_overlap((20, 20, 60, 60), t, H)["hot"]


def test_flame_verifier_rules():
    from vision.flame_verify import FlameVerifier
    rng = np.random.default_rng(0)
    base = rng.uniform(0, 255, (24, 24)).astype(np.float32)
    v = FlameVerifier()
    assert [v.update(base + rng.normal(0, 1, base.shape), False) for _ in range(8)][-1] == "NO_HEAT"
    v = FlameVerifier()
    assert [v.update(base + rng.normal(0, 1, base.shape), True) for _ in range(8)][-1] == "PHOTO"
    v = FlameVerifier()
    assert [v.update(rng.uniform(0, 255, (24, 24)).astype(np.float32), True) for _ in range(12)][-1] == "REAL"
    v = FlameVerifier()
    loop = [rng.uniform(0, 255, (24, 24)).astype(np.float32) for _ in range(5)]
    assert [v.update(loop[i % 5], True) for i in range(20)][-1] == "VIDEO"


# ------------------------------------------------------------------ 펌웨어 두뇌·가상 시험 (정라온·조찬웅)
@pytest.mark.parametrize("name", ["real_fire", "spray_delay", "photo_fire", "video_fire", "heater_only", "relight",
                                  "edge_switch", "power_loss", "estop", "link_loss", "limit_injection"])
def test_virtual_scenarios(name):
    from sim import scenarios
    r = getattr(scenarios, name)()
    assert r["pass"], r["detail"]


def test_watchdog_pulses_stop_on_hard_fault():
    from sim.harness import VirtualRig
    rig = VirtualRig(seed=0)
    rig.run(5.0)
    n = len(rig.link.hal.wdt_times)
    gaps = np.diff(rig.link.hal.wdt_times)
    assert n >= 4 and gaps.min() >= 920 and gaps.max() <= 1360      # TPS3430 창(0.92~1.36 s) 안
    rig.link.submit({"t": "service", "on": 1})
    rig.link.submit({"t": "trip"})
    rig.run(4.0)
    assert len(rig.link.hal.wdt_times) <= n + 1 and rig.link.tel["hard"] == "TEST_TRIP"


def test_feedback_beats_fixed_aim():
    from sim import scenarios
    r = scenarios.aim_compare(repeat=1, bias_deg=5.0)
    assert r["pass"], r["detail"]


# ------------------------------------------------------------------ 판단부 입출력 (정승건)
def test_mirror_link_sends_same_commands_to_second_pico():
    """건식 통합용 미러: 판단은 가상 Pico 로 하고, 같은 명령이 두 번째 Pico(건식)에도 거부 없이 전달되는지."""
    from backend.rpi.pico_link import MirrorLink
    from sim.fake_pico import SimPicoLink
    from sim.harness import VirtualRig
    from sim.world import World
    rig = VirtualRig(seed=1)
    w2 = World(rig.cfg, seed=2)                      # 실물 대신 두 번째 가상 Pico(자기만의 가상 세계)

    class Second(SimPicoLink):
        def tick(self):
            w2.step(rig.dt / rig.sub)
            super().tick()

    second = Second(w2)
    rig.link = MirrorLink(rig.link, second)
    second.start()
    second.submit({"t": "dry", "on": 1})
    rig.du.command({"action": "start"})
    rig.run(1.0)
    rig.world.add_fire(0.9, 0.6)
    rig.run(40, until=lambda: bool(rig.events))
    assert rig.events and rig.events[0]["result"] == "SUCCESS"
    assert rig.link.real_sent > 50 and rig.link.real_naks == 0
    cmds = [m for m, r in second.log if m.get("t") == "cmd"]
    assert cmds and all(r and r[0]["t"] == "ack" for m, r in second.log if m.get("t") == "cmd")
    assert second.core.dry and w2.used_b == 0        # 건식 유지 → 두 번째 Pico 는 밸브를 열지 않음
    assert abs(w2.nozzles["N1"].pan) + abs(w2.nozzles["N1"].tilt) > 1.0     # 서보는 실제로 움직였음


def test_failover_rule():
    from backend.rpi.infer_client import Failover
    f = Failover(4, 10.0)
    assert [f.report(False, t * 0.5) for t in range(4)] == [None, None, None, "EDGE"]
    assert f.report(True, 3.0) is None and f.report(False, 3.5) is None       # 정상이 끊기면 10초를 다시 셈
    assert f.report(True, 4.0) is None and f.report(True, 13.9) is None
    assert f.report(True, 14.0) == "CLOUD"


def test_thermal_udp_packets():
    from backend.rpi.sources import ThermalReceiver, pack_thermal
    r = ThermalReceiver(0)
    t = np.linspace(-5, 310, 768, dtype=np.float32).reshape(24, 32)
    for p in pack_thermal(1, 7, t):
        r.feed(p)
    assert np.allclose(r.read(), t, atol=0.011)
    r.close()


def test_outbox_survives_offline(tmp_path):
    from backend.rpi.uplink import Outbox, Uplink
    sent, state = [], {"online": False}

    def send(payload):
        if not state["online"]:
            raise ConnectionError
        sent.append(payload)
        return {"commands": [{"action": "start"}]}

    up = Uplink(send, Outbox(tmp_path / "o.db"))
    up.push("event", {"result": "SUCCESS"})
    up.sync({"state": "IDLE"})
    assert not up.online and up.outbox.count() == 1                 # 끊긴 동안은 쌓아 둠
    state["online"] = True
    up.sync({"state": "IDLE"})
    assert up.online and up.outbox.count() == 0 and sent[0]["items"][0]["body"]["result"] == "SUCCESS"
    assert up.pull_commands() == [{"action": "start"}]


# ------------------------------------------------------------------ 서버 API (정승건 ↔ 정승민)
@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    import threading

    from fastapi.testclient import TestClient

    from backend.run_demo import build
    app, dev = build(db_path=tmp_path_factory.mktemp("db") / "t.db")
    threading.Thread(target=dev.loop, daemon=True).start()
    c = TestClient(app)
    tok = c.post("/api/login", json={"username": "admin", "password": "flare1234"}).json()["token"]
    c.headers["Authorization"] = "Bearer " + tok
    return c, dev


def _wait(fn, sec=40.0):
    t0 = time.time()
    while time.time() - t0 < sec:
        if fn():
            return True
        time.sleep(0.2)
    return False


def test_api_requires_login(demo):
    from fastapi.testclient import TestClient
    c, _ = demo
    assert TestClient(c.app).get("/api/status").status_code == 401
    assert c.post("/api/login", json={"username": "admin", "password": "wrong"}).status_code == 401


def test_api_full_flow(demo):
    c, dev = demo
    assert _wait(lambda: c.get("/api/status").json()["status"].get("state") == "STOPPED", 10)
    assert c.post("/api/control/start").json()["ok"]
    assert _wait(lambda: c.get("/api/status").json()["status"]["state"] == "IDLE", 10)
    assert c.get("/api/frame/C1").headers["content-type"] == "image/jpeg"
    assert c.get("/api/thermal/C2").status_code == 200
    c.post("/sim/fire", json={"values": {"x": 0.9, "y": 0.6, "kind": "real"}})
    assert _wait(lambda: len(c.get("/api/events").json()) >= 1, 60)
    ev = c.get("/api/events").json()[0]
    assert ev["result"] == "SUCCESS" and ev["spray_delay_s"] <= 5.0 and ev["confirmed_at"] > 1.6e9
    kinds = [a["kind"] for a in c.get("/api/alerts").json()]
    assert "CONFIRMED" in kinds and "SUPPRESSED" in kinds
    assert c.get("/api/metrics").json()["events"]["success"] >= 1


def test_api_estop_and_release(demo):
    c, _ = demo
    c.post("/api/control/estop")
    assert _wait(lambda: c.get("/api/status").json()["status"]["state"] == "ESTOP", 10)
    c.post("/api/control/start")                                    # 비상정지 중에는 시작이 먹지 않아야 함
    time.sleep(1.0)
    assert c.get("/api/status").json()["status"]["state"] == "ESTOP"
    c.post("/api/control/estop_release")
    assert _wait(lambda: c.get("/api/status").json()["status"]["state"] == "STOPPED", 10)
    assert any(a["action"] == "control:estop" for a in c.get("/api/audit").json())


def test_api_settings_tests_calib(demo):
    c, _ = demo
    assert c.put("/api/settings", json={"values": {"nope": 1}}).status_code == 400
    assert c.put("/api/settings", json={"values": {"reaim_max": 4}}).json()["saved"]["reaim_max"] == 4
    assert _wait(lambda: c.get("/api/settings").json()["values"]["reaim_max"] == 4, 10)
    c.post("/api/control/start")
    assert _wait(lambda: c.get("/api/status").json()["status"]["state"] == "IDLE", 10)
    assert c.post("/api/tests/run", json={"mode": "feedback", "x": 0.75, "y": 0.75, "nozzle": "N1"}).json()["ok"]
    assert _wait(lambda: len(c.get("/api/tests").json()) >= 1, 30)
    t = c.get("/api/tests").json()[0]
    assert t["aim_mode"] == "feedback" and t["reached"] == 1
    assert c.patch(f"/api/tests/{t['id']}", json={"false_alarm": 1}).json()["ok"]
    cov = c.get("/api/coverage", params={"height": 2.4, "flow": 0.94}).json()
    assert abs(cov["radius_m"] - 2.53) < 0.05
