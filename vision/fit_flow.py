"""유량–거리 실측표로 '노즐 구멍의 유효 지름'을 맞추는 도구 (담당: 조찬웅, 측정: 정라온).

설계 계산은 구멍 지름 1.0 mm 를 가정하지만, 실제 노즐은 물줄기가 퍼지거나 가늘어져 사거리가 다릅니다.
hw_tools 의 flowtable 로 잰 표(data/calib/flow_table_N1.csv)를 넣으면, 계산 사거리가 실측과 가장 가까워지는
지름을 찾아 줍니다. 그 값을 config/local.yaml 의 site.orifice_mm 에 적습니다.

    python -m vision.fit_flow --csv data/calib/flow_table_N1.csv
"""
import argparse
import csv

import numpy as np

from common.config import load_config

from .aiming import ballistic_reach, flow_to_speed


def main() -> None:
    ap = argparse.ArgumentParser(description="유효 노즐 지름 맞춤")
    ap.add_argument("--csv", required=True)
    a = ap.parse_args()
    cfg = load_config()
    h = cfg["site"]["nozzle_height"]
    rows = []
    with open(a.csv, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            q = float(r["q_measured"]) if float(r["q_measured"]) > 0.05 else float(r["q_target"])
            rows.append((q, float(r["tilt"]), float(r["dist_measured"])))
    if len(rows) < 3:
        raise SystemExit("측정 줄이 3줄 이상 필요합니다.")
    best = None
    for d in np.arange(0.6, 2.01, 0.01):
        err = np.sqrt(np.mean([(ballistic_reach(t, h, flow_to_speed(q, d)) - m) ** 2 for q, t, m in rows]))
        if best is None or err < best[1]:
            best = (float(d), float(err))
    print(f"{'유량 L/min':>10}{'틸트':>7}{'실측 m':>9}{'1.0 mm 계산':>13}{'맞춘 지름 계산':>15}")
    for q, t, m in rows:
        print(f"{q:>10.2f}{t:>7.0f}{m:>9.2f}{ballistic_reach(t, h, flow_to_speed(q, 1.0)):>13.2f}{ballistic_reach(t, h, flow_to_speed(q, best[0])):>15.2f}")
    print(f"\n유효 지름 = {best[0]:.2f} mm (평균 오차 {best[1] * 100:.1f} cm)")
    print(f"config/local.yaml 에 다음을 적으세요:\n  site:\n    orifice_mm: {best[0]:.2f}")
    if best[1] > 0.15:
        print("[주의] 오차가 15 cm 를 넘습니다. 유량 센서 보정(flowcal)과 거리 측정을 다시 확인하세요.")


if __name__ == "__main__":
    main()
