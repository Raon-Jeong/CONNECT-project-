"""계약 점검: 각 파트가 '공통 약속'을 지키는지 한 번에 확인합니다(통합 날 가장 먼저 실행).

    python -m integration.contract_check                       # 가상 부품으로 전부 점검
    python -m integration.contract_check --weights runs/fire_n/weights/best.pt     # 실제 모델도 점검
    python -m integration.contract_check --server http://127.0.0.1:8000 --infer http://127.0.0.1:8100
    python -m integration.contract_check --pico auto           # 실물 Pico 도 점검

실패한 줄의 [담당] 이 가장 먼저 고칩니다.
"""
import argparse
import sys
import time
import traceback

import cv2
import numpy as np

from common.config import load_config
from common.schemas import CLASSES, STATES, Detection

RESULTS = []


def check(owner: str, name: str, fn) -> None:
    try:
        msg = fn() or ""
        RESULTS.append((True, owner, name, msg))
    except Exception as e:  # noqa: BLE001
        RESULTS.append((False, owner, name, f"{type(e).__name__}: {e}"))
        if "-v" in sys.argv:
            traceback.print_exc()


def main() -> None:
    ap = argparse.ArgumentParser(description="계약 점검")
    ap.add_argument("--weights", default=None)
    ap.add_argument("--server", default=None)
    ap.add_argument("--infer", default=None)
    ap.add_argument("--pico", default=None, help="auto 또는 포트 이름")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    cfg = load_config()

    # ---- 공통 (PM)
    def c_config():
        from sim.fake_pico import drive_config as dc
        lim = cfg["limits"]
        assert (lim["cmd_ttl_ms"], lim["spray_max_ms"], lim["event_volume_l"]) == (dc.CMD_TTL_MS, dc.SPRAY_MAX_MS, dc.EVENT_VOLUME_L), \
            "config/default.yaml 의 limits 와 firmware/pico2_drive/drive_config.py 가 다릅니다"
        return f"노즐 {len(cfg['nozzles'])}개, 카메라 {len(cfg['cameras'])}조"
    check("정라온", "설정 파일과 펌웨어 한도가 같음", c_config)

    # ---- 검출기 (고은결)
    def c_detector():
        from ai.detector import load_detector
        det = load_detector(a.weights)
        img = np.full((360, 640, 3), 60, np.uint8)
        cv2.circle(img, (320, 200), 25, (0, 140, 255), -1)
        out = det.detect(img)
        assert isinstance(out, list) and all(isinstance(d, Detection) for d in out), "detect() 는 Detection 목록을 돌려줘야 함"
        assert all(d.cls in CLASSES and 0 <= d.conf <= 1 for d in out), f"클래스 이름은 {CLASSES} 중 하나"
        t = time.perf_counter()
        for _ in range(5):
            det.detect(img)
        return f"{det.name}: 검출 {len(out)}개, {(time.perf_counter() - t) / 5 * 1000:.0f} ms/장"
    check("고은결", "검출기 detect() 의 입출력", c_detector)

    def c_infer_server():
        from fastapi.testclient import TestClient

        from ai.detector import load_detector
        from ai.infer_server import create_app
        c = TestClient(create_app(load_detector(a.weights)))
        assert c.get("/health").json()["ok"]
        ok, jpg = cv2.imencode(".jpg", np.full((360, 640, 3), 60, np.uint8))
        r = c.post("/infer?cam=C1", content=jpg.tobytes()).json()
        assert set(r) >= {"dets", "ms", "model"}
        return "응답 키 dets, ms, model"
    check("고은결", "추론 서버 /health, /infer", c_infer_server)

    # ---- 계산 모듈 (조찬웅)
    def c_vision():
        from sim.harness import VirtualRig
        from vision.aiming import NozzleModel
        from vision.allocator import allocate
        rig = VirtualRig(seed=0)
        aims = allocate((0.75, 0.75), rig.du.models)
        assert aims and {"pan", "tilt", "q", "reachable"} <= set(aims[0])
        assert isinstance(rig.du.models["N1"], NozzleModel)
        return f"노즐 할당 {[x['nozzle'] for x in aims]}"
    check("조찬웅", "조준·할당 함수의 입출력", c_vision)

    def c_virtual():
        from sim import scenarios
        r1, r2 = scenarios.real_fire(), scenarios.photo_fire()
        assert r1["pass"], r1["detail"]
        assert r2["pass"], r2["detail"]
        return "실제 불 진압 / 사진 속 불 분사 없음"
    check("조찬웅", "가상 시험 2종", c_virtual)

    # ---- 구동 제한 (정라온)
    def c_firmware():
        from sim import scenarios
        r = scenarios.limit_injection()
        assert r["pass"], r["detail"]
        return r["detail"]
    check("정라온", "펌웨어 두뇌: 한도 초과 명령 차단", c_firmware)

    if a.pico:
        def c_pico():
            from backend.rpi.pico_link import PicoLink
            link = PicoLink(None if a.pico == "auto" else a.pico)
            info = link.start()
            time.sleep(0.5)
            tel = dict(link.tel)
            link.close()
            assert tel.get("t") == "tel", "상태 보고(tel)가 오지 않음"
            return f"펌웨어 {info['fw']}, 포트 {link.port}, K1 {tel['k1']}, 수위 {tel['lvl']}"
        check("정라온", "실물 Pico 응답", c_pico)

    # ---- 판단부·서버 (정승건)
    def c_decision():
        from sim.harness import VirtualRig
        rig = VirtualRig(seed=0)
        st = rig.du.status()
        assert st["state"] in STATES and {"state_ko", "reason", "fire", "units", "settings"} <= set(st)
        return "status() 키 확인"
    check("정승건", "판단부 status() 모양", c_decision)

    def c_api():
        import tempfile
        from pathlib import Path

        from fastapi.testclient import TestClient

        from backend.server.app import create_app
        c = TestClient(create_app(cfg, db_path=Path(tempfile.mkdtemp()) / "c.db"))
        tok = c.post("/api/login", json={"username": "admin", "password": "flare1234"}).json()["token"]
        c.headers["Authorization"] = "Bearer " + tok
        for path in ("/api/status", "/api/alerts", "/api/events", "/api/metrics", "/api/settings", "/api/tests", "/api/calib/N1", "/api/audit"):
            assert c.get(path).status_code == 200, path
        r = c.post("/device/sync", json={"status": {"state": "IDLE"}, "items": [{"kind": "alert", "body": {"ts": 1.0, "kind": "INFO", "message": "점검"}}]},
                   headers={"X-Device-Key": "flare-device"}).json()
        assert "commands" in r and c.get("/api/alerts").json()[0]["message"] == "점검"
        return "화면용 주소 8개 + 장치 동기화"
    check("정승건", "서버 API 주소와 응답", c_api)

    # ---- 화면 (정승민)
    def c_front():
        import ast
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / "frontend"
        files = [root / "app.py", root / "flare_api.py"] + sorted((root / "views").glob("*.py"))
        for f in files:
            ast.parse(f.read_text(encoding="utf-8"), str(f))
        return f"화면 파일 {len(files)}개 문법 확인"
    check("정승민", "화면 코드 문법", c_front)

    # ---- 켜져 있는 서버 (선택)
    if a.server:
        def c_live_server():
            import requests
            r = requests.get(a.server.rstrip("/") + "/health", timeout=3).json()
            assert r["ok"]
            return f"장치 연결 {'됨' if r['device_online'] else '안 됨'}"
        check("정승건", f"켜져 있는 관제 서버 {a.server}", c_live_server)
    if a.infer:
        def c_live_infer():
            import requests
            r = requests.get(a.infer.rstrip("/") + "/health", timeout=3).json()
            assert r["ok"]
            return f"모델 {r['model']}"
        check("고은결", f"켜져 있는 추론 서버 {a.infer}", c_live_infer)

    print(f"{'결과':<5}{'담당':<8}{'점검 항목':<36}내용")
    print("-" * 96)
    for ok, owner, name, msg in RESULTS:
        print(f"{'통과' if ok else '실패':<5}{owner:<8}{name:<36}{msg}")
    bad = [r for r in RESULTS if not r[0]]
    print("-" * 96)
    print(f"{len(RESULTS)}건 중 {len(RESULTS) - len(bad)}건 통과" + ("" if not bad else " — 실패한 줄의 담당이 먼저 고칩니다."))
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    main()
