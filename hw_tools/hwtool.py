"""하드웨어 점검 도구 (담당: 정라온). 노트북(또는 Raspberry Pi)에 Pico 2 를 USB 로 꽂고 씁니다.

    python -m hw_tools.hwtool ports                       # 꽂힌 포트 보기
    python -m hw_tools.hwtool monitor                     # 상태 보고를 사람이 읽기 쉽게 표시
    python -m hw_tools.hwtool servo --nz 1 --pan 0 --tilt 20     # 서보만 움직이기(건식)
    python -m hw_tools.hwtool sweep --nz 1                # 서보를 허용 범위 안에서 천천히 왕복
    python -m hw_tools.hwtool out --name vs1 --ms 500     # 밸브·펌프 하나만 잠깐 켜기(점검 모드)
    python -m hw_tools.hwtool spray --nz 1 --pan 0 --tilt 20 --q 0.8 --sec 2    # 실제 분사
    python -m hw_tools.hwtool aim --nz 1 --x 0.75 --y 0.75      # 바닥 좌표로 조준(레이저 포인터 확인)
    python -m hw_tools.hwtool flowcal --sec 9             # 유량 센서 보정(계량컵)
    python -m hw_tools.hwtool flowtable --nz 1            # 유량–거리 표 실측
    python -m hw_tools.hwtool calib --nz 1                # 9위치 × 3회 시험 분사 기록(보정 회귀용)
    python -m hw_tools.hwtool inject                      # 한도 초과 명령 주입 시험(전부 거부되어야 함)
    python -m hw_tools.hwtool estop                       # 비상정지·watchdog 차단 시간 측정

실물이 없을 때는 맨 뒤에 --sim 을 붙이면 가상 Pico 로 같은 명령을 연습할 수 있습니다.
"""
import argparse
import csv
import math
import threading
import time

from common.config import DATA_DIR, load_config
from common.protocol import NAK_WHY
from vision import calib as vcalib
from vision.aiming import NozzleModel, ballistic_reach, flow_to_speed


class Bench:
    """Pico 와 이어진 작업대. 0.15초마다 ping 을 보내 '판단부가 살아 있음'을 알립니다."""

    def __init__(self, sim: bool, port: str | None):
        self.sim = sim
        self._run = True
        self.lock = threading.Lock()
        if sim:
            from sim.fake_pico import SimPicoLink
            from sim.world import World
            self.world = World(load_config(), seed=1)
            self.link = SimPicoLink(self.world)
            threading.Thread(target=self._physics, daemon=True).start()
        else:
            from backend.rpi.pico_link import PicoLink
            self.link = PicoLink(port)
        self.info = self.link.start()
        threading.Thread(target=self._pinger, daemon=True).start()
        time.sleep(0.3)

    def _physics(self) -> None:
        t0 = time.monotonic()
        while self._run:
            with self.lock:
                self.world.step(max(0.0, (time.monotonic() - t0) - self.world.t))
                self.link.tick()
            time.sleep(0.01)

    def _pinger(self) -> None:
        while self._run:
            with self.lock:
                self.link.submit({"t": "ping"})
            time.sleep(0.15)

    @property
    def tel(self) -> dict:
        return self.link.tel

    def req(self, msg: dict, raw: bool = False) -> dict:
        """보내고 응답(ack/nak)을 받습니다."""
        with self.lock:
            if self.sim:
                r = self.link.send_raw(msg) if raw else self.link.submit(msg)
                return r[0] if r else {"t": "none"}
            if raw:
                self.link.send_raw(msg)
                seq = msg.get("seq")
            else:
                self.link.submit(msg)
                seq = self.link.seq
        t0 = time.time()
        while time.time() - t0 < 0.8:
            for r in self.link.poll_replies():
                if r.get("seq") == seq or (raw and r.get("t") == "nak"):
                    return r
            time.sleep(0.01)
        return {"t": "none"}

    def must(self, msg: dict, what: str) -> bool:
        r = self.req(msg)
        if r.get("t") == "ack":
            return True
        why = r.get("why", "응답 없음")
        print(f"  [거부] {what}: {why} — {NAK_WHY.get(why, '')}")
        return False

    def close(self) -> None:
        self.req({"t": "stop"})
        self._run = False
        time.sleep(0.2)
        self.link.close()


def show_tel(t: dict) -> str:
    if not t:
        return "(아직 상태 보고 없음)"
    a = t["ang"]
    return (f"\n  각도   N1 팬 {a[0]:6.1f} 틸트 {a[1]:5.1f} | N2 팬 {a[2]:6.1f} 틸트 {a[3]:5.1f}"
            f"\n  밸브   직분사 {t['vj']}  스프링클러 {t['vs']}  펌프A {t['pa']}  펌프B {t['pb']}%"
            f"\n  유량   A {t['qa']:.2f}  B {t['qb']:.2f} L/min  누적 {t['vol']:.3f} L  압력 A {t['pra']:.2f}  B {t['prb']:.2f} MPa"
            f"\n  상태   수위(하한정상,상한) {t['lvl']}  K1 {t['k1']}  상용 {t['ac']}  배터리 {t['vbat']:.1f} V  레일 {t['vrail']:.1f} V"
            f"  고장 '{t['flt']}'  하드 '{t['hard']}'")


def model_for(nz: int) -> NozzleModel:
    cfg = load_config()
    name = [n for n, c in cfg["nozzles"].items() if c["id"] == nz][0]
    cal = vcalib.load_calib(DATA_DIR / "calib" / f"shots_{name}.csv")
    return NozzleModel(name, cfg["nozzles"][name], cfg["site"]["nozzle_height"], cfg["site"]["orifice_mm"], cfg["flow"], cal)


def move(b: Bench, nz: int, pan: float, tilt: float, wait: float = 1.0) -> bool:
    ok = b.must({"t": "cmd", "nz": nz, "pan": pan, "tilt": tilt, "jet": 0, "spr": 0, "q": 0, "dur": 0}, "서보 이동")
    time.sleep(wait)
    return ok


def spray(b: Bench, nz: int, pan: float, tilt: float, q: float, sec: float, spr: int = 0, jet: int = 1) -> bool:
    """sec 초 동안 분사. 명령 1개는 최대 3초라 1초마다 다시 보냅니다."""
    t_end = time.time() + sec
    while time.time() < t_end:
        left = max(0.2, min(1.2, t_end - time.time()))
        if not b.must({"t": "cmd", "nz": nz, "pan": pan, "tilt": tilt, "jet": jet, "spr": spr, "q": q,
                       "dur": int(left * 1000)}, "분사"):
            return False
        time.sleep(min(0.9, left))
    b.req({"t": "stop"})
    return True


# ---------------------------------------------------------------- 명령들
def cmd_ports(a) -> None:
    from backend.rpi.pico_link import find_port, list_ports_text
    rows = list_ports_text()
    print("꽂힌 직렬 포트:")
    for r in rows or ["(없음)"]:
        print("  ", r)
    print("Pico 로 보이는 포트:", find_port() or "찾지 못함")


def show_hw(info: dict) -> None:
    hw = info.get("hw")
    if not hw:
        return
    yn = lambda v: "찾음" if v else "못 찾음"
    print(f"I2C 에서 찾은 주소: {hw.get('i2c')}  |  서보 드라이버 PCA9685(0x40): {yn(hw.get('pca9685'))}"
          f"  |  측정 칩 ADS1115(0x48): {yn(hw.get('ads1115'))}")


def cmd_monitor(a) -> None:
    b = Bench(a.sim, a.port)
    print("Pico 응답:", b.info)
    show_hw(b.info)
    t_end = time.time() + a.sec
    try:
        while time.time() < t_end:
            print(show_tel(b.tel))
            time.sleep(1.0)
    finally:
        b.close()


def cmd_servo(a) -> None:
    b = Bench(a.sim, a.port)
    b.must({"t": "dry", "on": 1}, "건식 모드")
    if move(b, a.nz, a.pan, a.tilt, a.hold):
        print("이동 완료:", show_tel(b.tel))
    b.close()


def cmd_sweep(a) -> None:
    b = Bench(a.sim, a.port)
    b.must({"t": "dry", "on": 1}, "건식 모드")
    try:
        for pan, tilt in ((0, 0), (-45, 0), (45, 0), (0, 0), (0, 20), (0, 40), (0, 0), (-30, 30), (30, 30), (0, 0)):
            print(f"  노즐 {a.nz}: 팬 {pan:+4d}도, 틸트 {tilt:2d}도")
            if not move(b, a.nz, pan, tilt, 1.5):
                break
    finally:
        b.req({"t": "home"})
        time.sleep(1.0)
        b.close()


def cmd_out(a) -> None:
    b = Bench(a.sim, a.port)
    b.must({"t": "service", "on": 1}, "점검 모드")
    if b.must({"t": "raw", "out": a.name, "on": 1, "ms": a.ms, "duty": a.duty}, f"출력 {a.name}"):
        print(f"{a.name} 을(를) {a.ms} ms 동안 켭니다.")
        t_end = time.time() + a.ms / 1000 + 0.4
        while time.time() < t_end:
            print("  ", show_tel(b.tel))
            time.sleep(0.3)
    b.req({"t": "service", "on": 0})
    b.close()


def cmd_spray(a) -> None:
    b = Bench(a.sim, a.port)
    b.req({"t": "reset_event"})
    print("3초 뒤 분사합니다. 물이 튈 수 있으니 물러나세요.")
    time.sleep(3)
    if move(b, a.nz, a.pan, a.tilt, 1.0):
        spray(b, a.nz, a.pan, a.tilt, a.q, a.sec, a.spr, 0 if a.spr_only else 1)
        time.sleep(0.5)
        print("끝:", show_tel(b.tel))
    b.close()


def cmd_aim(a) -> None:
    m = model_for(a.nz)
    r = m.aim(a.x, a.y)
    print(f"바닥 ({a.x:.2f}, {a.y:.2f}) m → 팬 {r['pan']:+.1f}도, 틸트 {r['tilt']:.1f}도, 유량 {r['q']:.2f} L/min, "
          f"수평 거리 {r['dist']:.2f} m, 닿음 {'예' if r['reachable'] else '아니오(허용 각 밖)'}")
    if a.laser:
        s = math.degrees(math.atan2(r["dist"], m.h))
        print(f"  (레이저는 직선이므로 틸트 {s:.1f}도로 움직입니다)")
        r["tilt"] = s
    if not r["reachable"]:
        return
    b = Bench(a.sim, a.port)
    b.must({"t": "dry", "on": 1}, "건식 모드")
    move(b, a.nz, r["pan"], r["tilt"], a.hold)
    print("지금 레이저 점(또는 노즐 방향)이 목표에 있는지 확인하세요:", show_tel(b.tel))
    b.close()


def cmd_flowcal(a) -> None:
    b = Bench(a.sim, a.port)
    import sys
    sys.path.insert(0, str(DATA_DIR.parent / "firmware" / "pico2_drive"))
    import drive_config as dc
    print("유량 센서 B 보정: 노즐 1 직분사를 계량컵(또는 저울 위 통)에 받습니다.")
    input("  노즐 1 아래에 통을 놓고 Enter ")
    b.req({"t": "reset_event"})
    move(b, 1, 0, 0, 1.0)
    spray(b, 1, 0, 0, a.q, a.sec)
    time.sleep(1.0)
    vol = b.tel.get("vol", 0.0)
    print(f"  Pico 가 센 양: {vol * 1000:.0f} mL (지금 설정 FLOW_K_B = {dc.FLOW_K_B:.0f} 펄스/L 기준)")
    ml = float(input("  실제로 받은 양(mL)을 입력: "))
    if ml > 0 and vol > 0:
        k = dc.FLOW_K_B * (vol * 1000) / ml
        print(f"  → drive_config.py 의 FLOW_K_B 를 {k:.0f} 으로 바꾸고 Pico 에 다시 저장하세요. (오차 {abs(vol * 1000 - ml) / ml * 100:.1f} %)")
    b.close()


def cmd_flowtable(a) -> None:
    b = Bench(a.sim, a.port)
    m = model_for(a.nz)
    path = DATA_DIR / "calib" / f"flow_table_N{a.nz}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"유량–거리 표: 노즐 {a.nz}, 팬 0도, 틸트 {a.tilt}도 고정. 유량을 바꿔 가며 물이 떨어진 곳까지의 수평 거리를 잽니다.")
    rows = []
    for q in (0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1):
        input(f"  유량 목표 {q:.1f} L/min — 준비되면 Enter ")
        b.req({"t": "reset_event"})
        move(b, a.nz, 0, a.tilt, 1.0)
        spray(b, a.nz, 0, a.tilt, q, 3.0)
        qb, pb = b.tel.get("qb", 0.0), b.tel.get("pb", 0)
        pred = ballistic_reach(a.tilt, m.h, flow_to_speed(q, m.d_mm))
        s = input(f"    노즐 바로 아래에서 착수점까지 거리(cm), 계산값 {pred * 100:.0f} cm: ")
        if s.strip():
            rows.append([q, round(qb, 2), pb, a.tilt, float(s) / 100, round(pred, 3)])
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["q_target", "q_measured", "pump_duty", "tilt", "dist_measured", "dist_model"])
        w.writerows(rows)
    print("저장:", path)
    b.close()


def cmd_calib(a) -> None:
    b = Bench(a.sim, a.port)
    m = model_for(a.nz)
    cfg = load_config()
    W, D = cfg["site"]["room"]["width"], cfg["site"]["room"]["depth"]
    pts = [(W * i / 4, D * j / 4) for i in (1, 2, 3) for j in (1, 2, 3)]
    path = DATA_DIR / "calib" / f"shots_{m.name}.csv"
    print(f"보정 기록: 노즐 {m.name}, 바닥 9곳 × {a.rounds}회. 기록 파일 {path}")
    print("  각 위치에서 1.5초 분사한 뒤, 물이 떨어진 곳의 바닥 좌표 x y 를 cm 로 입력합니다(건너뛰려면 그냥 Enter).")
    m.calib = None                      # 보정 기록은 항상 '기하 계산 각도'로 쏴서 모읍니다
    for r in range(a.rounds):
        for (x, y) in pts:
            aim = m.aim(x, y)
            if not aim["reachable"]:
                print(f"  ({x:.2f}, {y:.2f}) 는 허용 각 밖 → 건너뜀")
                continue
            input(f"  [{r + 1}회차] 목표 ({x * 100:.0f}, {y * 100:.0f}) cm — 준비되면 Enter ")
            b.req({"t": "reset_event"})
            move(b, a.nz, aim["pan"], aim["tilt"], 1.0)
            spray(b, a.nz, aim["pan"], aim["tilt"], aim["q"], 1.5)
            s = input("    착수점 x y (cm): ").split()
            if len(s) == 2:
                vcalib.append_row(path, aim["pan"], aim["tilt"], aim["q"], float(s[0]) / 100, float(s[1]) / 100)
    rows = vcalib.load_rows(path)
    if len(rows) >= 6:
        fit = vcalib.fit_calib(rows)
        print(f"기록 {fit.n}줄, 회귀 오차 {fit.rmse_deg:.2f}도 (1도 이하면 양호, 3도 이상이면 입력 좌표를 다시 확인)")
    b.req({"t": "home"})
    b.close()


def cmd_inject(a) -> None:
    """잘못된 명령을 일부러 보내 전부 거부되는지 확인 (한도 초과 명령 100% 차단)."""
    b = Bench(a.sim, a.port)
    b.must({"t": "dry", "on": 1}, "건식 모드(물은 나오지 않음)")
    L = b.link
    good = {"t": "cmd", "nz": 1, "pan": 0.0, "tilt": 20.0, "jet": 1, "spr": 1, "q": 0.8, "dur": 1000}
    cases = [
        ("세션 번호 틀림", {**good, "sid": L.sid + 5, "seq": 10 ** 6, "pt": 0}, True, "SESSION"),
        ("예전 순번 재전송", {**good, "sid": L.sid, "seq": 1, "pt": 0}, True, "SEQ"),
        ("유효기간 지난 명령", {**good, "pt": -1}, False, "EXPIRED"),
        ("팬 각도 초과(+120도)", {**good, "pan": 120.0}, False, "ANGLE"),
        ("틸트 각도 초과(70도)", {**good, "tilt": 70.0}, False, "ANGLE"),
        ("틸트 음수(-10도)", {**good, "tilt": -10.0}, False, "ANGLE"),
        ("분사 5초 요구", {**good, "dur": 5000}, False, "DURATION"),
        ("유량 초과(3 L/min)", {**good, "q": 3.0}, False, "FLOW"),
        ("없는 노즐 번호", {**good, "nz": 7}, False, "NOZZLE"),
        ("숫자가 아닌 각도", {**good, "pan": "abc"}, False, "FORMAT"),
        ("점검 모드 아님에 raw", {"t": "raw", "out": "vj1", "on": 1, "ms": 500}, False, "MODE"),
    ]
    n_ok = 0
    print(f"{'결과':<5}{'넣은 명령':<26}{'기대':<11}실제")
    for name, msg, raw, want in cases:
        if msg.get("pt") == -1:
            msg["pt"] = b.tel.get("ms", 0) - 2000
        r = b.req(msg, raw=raw)
        got = r.get("why") if r.get("t") == "nak" else ("수락됨" if r.get("t") == "ack" else "응답 없음")
        ok = got == want
        n_ok += ok
        print(f"{'통과' if ok else '실패':<5}{name:<26}{want:<11}{got}")
        time.sleep(0.2)
    print(f"{len(cases)}건 중 {n_ok}건 차단 ({n_ok / len(cases) * 100:.0f} %)  — 100 % 여야 합니다.")
    print("밸브 상태(전부 0 이어야 함):", b.tel.get("vj"), b.tel.get("vs"))
    b.close()


def cmd_estop(a) -> None:
    b = Bench(a.sim, a.port)
    print("차단 시험. 구동 전원이 켜진 상태(K1 = 1)에서 시작합니다:", show_tel(b.tel))
    if a.watchdog:
        b.must({"t": "service", "on": 1}, "점검 모드")
        print("Pico 의 watchdog 펄스를 일부러 멈춥니다. 외부 watchdog 이 K1 을 끊어야 합니다(약 1~2초).")
        b.must({"t": "trip"}, "펄스 정지")
        t0 = time.time()
    else:
        print("지금 비상정지 버튼을 누르세요. (40초 기다림)")
        t0 = None
    t_end = time.time() + 40
    while time.time() < t_end:
        t = b.tel
        if t and t.get("k1") == 0:
            if t0:
                print(f"K1 개방 감지: 펄스 정지 후 {time.time() - t0:.2f}초")
            else:
                print("K1 개방 감지(구동 전원 차단).")
            time.sleep(0.5)
            print("현재:", show_tel(b.tel))
            print("레일 전압이 0 V 근처이고 밸브·펌프가 꺼져 있으면 정상입니다. 복귀는 비상정지를 돌려 풀고 RESET 버튼.")
            break
        time.sleep(0.02)
    else:
        print("40초 동안 K1 이 떨어지지 않았습니다. 배선(비상정지 접점, watchdog → 릴레이 RW → K1 코일)을 다시 확인하세요.")
    b._run = False
    time.sleep(0.2)
    b.link.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="FS-C 하드웨어 점검 도구")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        p = sub.add_parser(name, **kw)
        p.set_defaults(fn=fn)
        p.add_argument("--sim", action="store_true", help="가상 Pico 로 연습")
        p.add_argument("--port", default=None, help="포트 이름 (예: COM5, /dev/ttyACM0). 비우면 자동")
        return p

    add("ports", cmd_ports)
    add("monitor", cmd_monitor).add_argument("--sec", type=float, default=10)
    p = add("servo", cmd_servo)
    p.add_argument("--nz", type=int, default=1)
    p.add_argument("--pan", type=float, default=0)
    p.add_argument("--tilt", type=float, default=0)
    p.add_argument("--hold", type=float, default=2.0)
    add("sweep", cmd_sweep).add_argument("--nz", type=int, default=1)
    p = add("out", cmd_out)
    p.add_argument("--name", required=True, choices=["vs1", "vj1", "vs2", "vj2", "pa", "pb"])
    p.add_argument("--ms", type=int, default=500)
    p.add_argument("--duty", type=float, default=1.0)
    p = add("spray", cmd_spray)
    p.add_argument("--nz", type=int, default=1)
    p.add_argument("--pan", type=float, default=0)
    p.add_argument("--tilt", type=float, default=20)
    p.add_argument("--q", type=float, default=0.8)
    p.add_argument("--sec", type=float, default=2.0)
    p.add_argument("--spr", type=int, default=0, help="1 이면 스프링클러도 함께")
    p.add_argument("--spr-only", action="store_true", help="스프링클러만")
    p = add("aim", cmd_aim)
    p.add_argument("--nz", type=int, default=1)
    p.add_argument("--x", type=float, required=True)
    p.add_argument("--y", type=float, required=True)
    p.add_argument("--laser", action="store_true", help="레이저 포인터 확인용(물줄기 처짐 보정 없이 직선 각도)")
    p.add_argument("--hold", type=float, default=5.0)
    p = add("flowcal", cmd_flowcal)
    p.add_argument("--sec", type=float, default=9.0)
    p.add_argument("--q", type=float, default=0.8)
    p = add("flowtable", cmd_flowtable)
    p.add_argument("--nz", type=int, default=1)
    p.add_argument("--tilt", type=float, default=40.0)
    p = add("calib", cmd_calib)
    p.add_argument("--nz", type=int, default=1)
    p.add_argument("--rounds", type=int, default=3)
    add("inject", cmd_inject)
    add("estop", cmd_estop).add_argument("--watchdog", action="store_true", help="watchdog 차단 시험")
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
