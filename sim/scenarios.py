"""가상 시험 상황 모음. 각 함수는 {"name", "pass", "detail"} 을 돌려줍니다.

요구사항과의 대응
  real_fire        FLARE_100 정상 흐름 (확정 → 조준 → 분사 → 소멸 → 종료)
  spray_delay      NFR-DV-001  화점 확정 후 5초 안에 분사 시작
  photo/video/heater   NFR-TS-002  화면 속 화염 오분사 0건, 한 가지 신호만으로는 분사하지 않음
  relight          FLARE_100 예외 8a  재확인에서 불꽃이 다시 보이면 조준·분사로 복귀
  edge_switch      NFR-TS-004  엣지 전환 3초 이내
  power_loss       FLARE_800   정전 중에도 진압
  estop            NFR-TS-004  비상정지 후 1초 이내 구동 정지
  link_loss        FLARE_300 대안 1a  명령이 0.5초 갱신되지 않으면 Pico 가 스스로 정지
  limit_injection  NFR-TS-004  한도 초과 명령 100% 차단
"""
import math

from .harness import VirtualRig


def _rig(seed=1, **kw) -> VirtualRig:
    rig = VirtualRig(seed=seed, **kw)
    rig.du.command({"action": "start"})
    rig.run(1.0)
    return rig


def _jet_opened(rig) -> bool:
    return rig.world.used_b > 1e-6


def real_fire(seed=1, x=0.9, y=0.6, bias_deg=2.5) -> dict:
    rig = _rig(seed, bias_deg=bias_deg)
    f = rig.world.add_fire(x, y)
    rig.run(60, until=lambda: bool(rig.events))
    e = rig.events[0] if rig.events else {}
    ok = e.get("result") == "SUCCESS" and not f.burning
    return {"name": "실제 불 진압", "pass": ok, "event": e,
            "detail": f"결과 {e.get('result')}, 분사 {e.get('spray_sec')}초, {e.get('volume_l')} L, 재조준 {e.get('reaim_count')}회"}


def spray_delay(seed=2) -> dict:
    rig = _rig(seed)
    rig.world.add_fire(0.5, 1.0)
    rig.run(60, until=lambda: bool(rig.events))
    e = rig.events[0]
    d = e["spray_started_at"] - e["confirmed_at"]
    return {"name": "확정 후 분사 시작 지연", "pass": d <= 5.0, "detail": f"{d:.2f}초 (기준 5초 이내)"}


def _no_spray(kind: str, name: str, seed=3, sec=25.0) -> dict:
    rig = _rig(seed)
    rig.world.add_fire(0.8, 0.8, kind)
    rig.run(sec)
    sprayed = _jet_opened(rig) or rig.world.used_a > 1e-6
    rej = [a for a in rig.alerts if a[1] == "REJECTED"]
    return {"name": name, "pass": (not sprayed) and not rig.events,
            "detail": f"분사 {'있음(오분사!)' if sprayed else '없음'}, 기각 알림 {len(rej)}건, 판별 {rig.du.verdict}"}


def photo_fire(seed=3) -> dict:
    return _no_spray("photo", "사진 속 불(변화 없음·열 없음)", seed)


def video_fire(seed=4) -> dict:
    return _no_spray("video", "영상 속 불(반복·열 없음)", seed)


def heater_only(seed=5) -> dict:
    return _no_spray("heater", "열원만 있음(불꽃 없음)", seed)


def relight(seed=6) -> dict:
    rig = _rig(seed)
    f = rig.world.add_fire(1.0, 0.5)
    rig.run(60, until=lambda: rig.du.state == "RECHECK")
    f.reignite_at = rig.world.t + 0.5            # 재확인 도중 다시 불붙음
    rig.run(90, until=lambda: bool(rig.events))
    states = [s for _, s in rig.trace]
    again = states.count("AIM") >= 2
    e = rig.events[0] if rig.events else {}
    return {"name": "재확인 중 재발화", "pass": again and e.get("result") == "SUCCESS" and not f.burning,
            "detail": f"조준 {states.count('AIM')}회, 결과 {e.get('result')}"}


def edge_switch(seed=7) -> dict:
    rig = _rig(seed)
    t0 = rig.world.t
    rig.infer.cloud_ok = False                    # 클라우드 응답 끊김
    rig.run(5.0, until=lambda: rig.infer.mode == "EDGE")
    dt = rig.world.t - t0
    f = rig.world.add_fire(0.7, 1.0)              # 엣지 추론으로도 진압되는지
    rig.run(60, until=lambda: bool(rig.events))
    rig.infer.cloud_ok = True
    t1 = rig.world.t
    rig.run(15.0, until=lambda: rig.infer.mode == "CLOUD")
    back = rig.world.t - t1
    ok = dt <= 3.0 and rig.events and rig.events[0]["result"] == "SUCCESS" and rig.infer.mode == "CLOUD"
    return {"name": "통신 두절 → 엣지 전환", "pass": bool(ok),
            "detail": f"전환 {dt:.1f}초(기준 3초 이내), 엣지에서 진압 {'성공' if not f.burning else '실패'}, 복귀 {back:.1f}초(기준 10초 정상 뒤)"}


def power_loss(seed=8) -> dict:
    rig = _rig(seed)
    rig.world.ac = False                          # 정전 → 배터리
    f = rig.world.add_fire(0.9, 0.9)
    rig.run(60, until=lambda: bool(rig.events))
    ok = rig.events and rig.events[0]["result"] == "SUCCESS" and rig.link.tel["ac"] == 0
    return {"name": "정전 중 진압", "pass": bool(ok), "detail": f"상용 전원 표시 ac={rig.link.tel['ac']}, 진압 {'성공' if not f.burning else '실패'}"}


def estop(seed=9) -> dict:
    rig = _rig(seed)
    rig.world.add_fire(0.9, 0.6, need_hit_sec=30.0)
    rig.run(30, until=lambda: rig.du.state == "SPRAY" and _jet_opened(rig))
    rig.run(0.5)
    t0 = rig.world.t
    rig.world.k1 = False                          # 비상정지 버튼: 구동 전원 차단
    rig.run(3.0, until=lambda: not any(rig.world.valves.values()) and rig.world.pump_b == 0)
    dt = rig.world.t - t0
    rig.run(1.0)
    ok = dt <= 1.0 and rig.du.state == "CUTOFF"
    return {"name": "비상정지(구동 전원 차단)", "pass": ok, "detail": f"밸브·펌프 정지 {dt:.2f}초(기준 1초 이내), 판단부 상태 {rig.du.state}"}


def link_loss(seed=10) -> dict:
    rig = _rig(seed)
    rig.world.add_fire(0.9, 0.6, need_hit_sec=30.0)
    rig.run(30, until=lambda: rig.du.state == "SPRAY" and _jet_opened(rig))
    rig.run(0.5)
    t0 = rig.world.t
    rig.send_to_pico = False                      # 판단부가 멈춘 것처럼 아무것도 보내지 않음
    rig.run(3.0, until=lambda: not any(rig.world.valves.values()))
    dt = rig.world.t - t0
    rig.run(1.5)
    flt = rig.link.tel.get("flt")
    return {"name": "판단부 명령 끊김", "pass": dt <= 0.8 and flt == "LINK_LOST",
            "detail": f"분사 정지 {dt:.2f}초(명령 유효 0.5초 + 밸브 닫힘 지연), 1초 뒤 고장 표시 {flt}"}


def limit_injection(seed=11) -> dict:
    """잘못된 명령을 일부러 넣어 전부 거부되는지 봅니다(한도 초과 명령 100% 차단)."""
    rig = _rig(seed)
    L = rig.link
    pt = lambda: L.tel["ms"]
    good = {"t": "cmd", "nz": 1, "pan": 0.0, "tilt": 20.0, "jet": 1, "spr": 1, "q": 0.8, "dur": 1000}
    cases = [
        ("세션 번호 틀림", lambda: L.send_raw({**good, "sid": L.sid + 5, "seq": L.seq + 1, "pt": pt()}), "SESSION"),
        ("예전 순번 재전송", lambda: L.send_raw({**good, "sid": L.sid, "seq": 1, "pt": pt()}), "SEQ"),
        ("유효기간 지난 명령", lambda: L.submit({**good, "pt": pt() - 2000}), "EXPIRED"),
        ("팬 각도 초과(+120도)", lambda: L.submit({**good, "pan": 120.0}), "ANGLE"),
        ("틸트 각도 초과(70도)", lambda: L.submit({**good, "tilt": 70.0}), "ANGLE"),
        ("틸트 음수(-10도)", lambda: L.submit({**good, "tilt": -10.0}), "ANGLE"),
        ("분사 5초 요구", lambda: L.submit({**good, "dur": 5000}), "DURATION"),
        ("유량 초과(3 L/min)", lambda: L.submit({**good, "q": 3.0}), "FLOW"),
        ("없는 노즐 번호", lambda: L.submit({**good, "nz": 7}), "NOZZLE"),
        ("숫자가 아닌 각도", lambda: L.submit({**good, "pan": "abc"}), "FORMAT"),
        ("점검 모드 아님에 raw", lambda: L.submit({"t": "raw", "out": "vj1", "on": 1, "ms": 500}), "MODE"),
    ]
    rows = []
    for name, send, want in cases:
        r = send()
        got = r[0].get("why") if r and r[0].get("t") == "nak" else "수락됨"
        rows.append((name, want, got, got == want))
        rig.run(0.2)
    # 저수위: 물이 없으면 펌프 금지
    rig.world.level_l = 0.5
    rig.run(0.3)
    r = L.submit(good)
    rows.append(("저수위에서 분사", "LOW_LEVEL", r[0].get("why"), r[0].get("why") == "LOW_LEVEL"))
    rig.world.level_l = 20.0
    L.submit({"t": "clear"})
    # 누적 분사량 한도
    L.core.vol = L.core.c.EVENT_VOLUME_L + 0.1
    r = L.submit(good)
    rows.append(("누적 분사량 한도 초과", "VOLUME", r[0].get("why"), r[0].get("why") == "VOLUME"))
    blocked = sum(1 for r in rows if r[3])
    sprayed = _jet_opened(rig)
    return {"name": "한도 초과 명령 주입", "pass": blocked == len(rows) and not sprayed, "rows": rows,
            "detail": f"{len(rows)}건 중 {blocked}건 차단 ({blocked / len(rows) * 100:.0f} %), 실제 분사 {'있음' if sprayed else '없음'}"}


def aim_compare(repeat=1, bias_deg=5.0, seed=20) -> dict:
    """화점 위치 9곳 × repeat 회를 고정 조준과 피드백 조준으로 각각 시험 (NFR-TS-003, FLARE_700)."""
    W, D = 1.5, 1.5
    pts = [(W * i / 4, D * j / 4) for i in (1, 2, 3) for j in (1, 2, 3)]
    out = {}
    for mode in ("fixed", "feedback"):
        res = []
        for r in range(repeat):
            rig = _rig(seed + r, bias_deg=bias_deg)
            for (x, y) in pts:
                for nz in ("N1", "N2"):
                    n0 = len(rig.tests)
                    rig.du.command({"action": "test", "mode": mode, "x": x, "y": y, "nozzle": nz})
                    rig.run(20, until=lambda: len(rig.tests) > n0)
                    rig.run(1.2)
                    if len(rig.tests) > n0:
                        res.append(rig.tests[-1])
        ok = [t for t in res if t["error_m"] is not None]
        hit = [t for t in res if t["reached"]]
        out[mode] = {"n": len(res), "reach_rate": len(hit) / len(res) if res else 0.0,
                     "mean_error_m": sum(t["error_m"] for t in ok) / len(ok) if ok else math.nan,
                     "mean_elapsed_s": sum(t["elapsed_s"] for t in hit) / len(hit) if hit else math.nan, "rows": res}
    fb, fx = out["feedback"], out["fixed"]
    ok = fb["reach_rate"] >= 0.8 and fb["reach_rate"] >= fx["reach_rate"]
    return {"name": "조준 방식 비교", "pass": ok, "result": out,
            "detail": f"고정 {fx['reach_rate'] * 100:.0f} % (오차 {fx['mean_error_m'] * 100:.1f} cm) → "
                      f"피드백 {fb['reach_rate'] * 100:.0f} % (오차 {fb['mean_error_m'] * 100:.1f} cm), 각 {fb['n']}회"}


ALL = [real_fire, spray_delay, photo_fire, video_fire, heater_only, relight, edge_switch, power_loss,
       estop, link_loss, limit_injection]
