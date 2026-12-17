"""가상 시험 실행기 (담당: 조찬웅).

    python -m sim.run_virtual_test                 # 기본 시험 11종
    python -m sim.run_virtual_test --aim           # 조준 방식 비교(고정 ↔ 피드백)
    python -m sim.run_virtual_test --aim --repeat 3 --bias 6
    python -m sim.run_virtual_test --video demo.mp4 --kind real    # 가상 카메라 영상 저장(발표용)
    python -m sim.run_virtual_test --only photo_fire

결과는 화면에 표로 나오고 data/virtual_tests/ 에 csv 로도 남습니다.
"""
import argparse
import csv
import time

import cv2
import numpy as np

from common.config import DATA_DIR

from . import scenarios
from .harness import VirtualRig
from .render import thermal_to_bgr


def save_video(path: str, kind: str, seconds: float, seed: int) -> None:
    rig = VirtualRig(seed=seed)
    rig.du.command({"action": "start"})
    vw = None
    rig.run(1.0)
    rig.world.add_fire(0.9, 0.6, kind)
    end = rig.world.t + seconds
    while rig.world.t < end:
        rig.step()
        a = rig.du.annotate("C1", rig.frames["C1"])
        b = rig.du.annotate("C2", rig.frames["C2"])
        t = cv2.resize(thermal_to_bgr(rig.thermals["C1"]), (a.shape[1], a.shape[0]), interpolation=cv2.INTER_NEAREST)
        info = np.zeros_like(a)
        for i, line in enumerate([f"t = {rig.world.t:5.1f} s", f"state: {rig.du.state}",
                                  f"verdict: {rig.du.verdict}  hits: {int(sum(rig.du.window))}",
                                  f"flow B: {rig.link.tel.get('qb', 0)} L/min  vol: {rig.link.tel.get('vol', 0)} L",
                                  f"events: {len(rig.events)}"]):
            cv2.putText(info, line, (12, 30 + 28 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
        frame = np.vstack([np.hstack([a, b]), np.hstack([t, info])])
        if vw is None:
            vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 10, (frame.shape[1], frame.shape[0]))
        vw.write(frame)
        if rig.events and rig.du.state == "IDLE" and rig.world.t > rig.events[-1]["ended_at"] + 2:
            break
    vw.release()
    print(f"영상 저장: {path}  (가상 시간 {rig.world.t:.1f}초, 사건 {len(rig.events)}건)")


def main() -> None:
    ap = argparse.ArgumentParser(description="FS-C 가상 시험")
    ap.add_argument("--aim", action="store_true", help="조준 방식 비교 시험")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--bias", type=float, default=5.0, help="노즐 조립 각도 오차(도) — 클수록 계산만으로는 빗나감")
    ap.add_argument("--only", default=None, help="시험 이름 하나만 (예: photo_fire)")
    ap.add_argument("--video", default=None, metavar="파일.mp4")
    ap.add_argument("--kind", default="real", choices=["real", "photo", "video", "heater"])
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    out_dir = DATA_DIR / "virtual_tests"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%m%d_%H%M%S")

    if a.video:
        save_video(a.video, a.kind, a.seconds, a.seed)
        return
    if a.aim:
        t0 = time.time()
        r = scenarios.aim_compare(a.repeat, a.bias)
        print(f"\n조준 방식 비교 (화점 위치 9곳 × 노즐 2개 × {a.repeat}회, 조립 오차 ±{a.bias}도)")
        print(f"{'방식':<10}{'시험 수':>8}{'도달률':>10}{'평균 오차':>12}{'평균 소요':>12}")
        for mode, ko in (("fixed", "고정 조준"), ("feedback", "피드백 조준")):
            m = r["result"][mode]
            print(f"{ko:<10}{m['n']:>8}{m['reach_rate'] * 100:>9.0f}%{m['mean_error_m'] * 100:>10.1f} cm{m['mean_elapsed_s']:>10.2f} s")
        print(("통과" if r["pass"] else "미달") + f": 목표 = 도달률 80% 이상이며 고정 조준보다 높을 것  ({time.time() - t0:.0f}초 걸림)")
        with open(out_dir / f"aim_{stamp}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["aim_mode", "nozzle", "target_x", "target_y", "dist", "reached", "error_m", "elapsed_s", "reaim_count"])
            for mode in ("fixed", "feedback"):
                for t in r["result"][mode]["rows"]:
                    w.writerow([t["aim_mode"], t.get("nozzle"), t["target_x"], t["target_y"], t.get("dist"), t["reached"], t["error_m"], t["elapsed_s"], t["reaim_count"]])
        print(f"기록: {out_dir / f'aim_{stamp}.csv'}")
        return

    tests = [f for f in scenarios.ALL if not a.only or f.__name__ == a.only]
    if not tests:
        raise SystemExit("그런 시험 이름이 없습니다: " + ", ".join(f.__name__ for f in scenarios.ALL))
    rows = []
    print(f"{'결과':<6}{'시험':<28}내용")
    print("-" * 90)
    for fn in tests:
        r = fn()
        rows.append(r)
        print(f"{'통과' if r['pass'] else '실패':<6}{r['name']:<28}{r['detail']}")
        if fn is scenarios.limit_injection:
            for name, want, got, ok in r["rows"]:
                print(f"      {'O' if ok else 'X'} {name:<24} 기대 {want:<10} 실제 {got}")
    n_ok = sum(r["pass"] for r in rows)
    print("-" * 90)
    print(f"{len(rows)}건 중 {n_ok}건 통과")
    with open(out_dir / f"basic_{stamp}.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["name", "pass", "detail"])
        for r in rows:
            w.writerow([r["name"], int(r["pass"]), r["detail"]])
    raise SystemExit(0 if n_ok == len(rows) else 1)


if __name__ == "__main__":
    main()
