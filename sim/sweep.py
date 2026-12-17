"""조정 값 탐색: 판단 기준 값을 바꿔 가며 가상 시험을 돌려 표로 보여 줍니다 (담당: 조찬웅).

    python -m sim.sweep --param reaim_gain --values 0.3 0.45 0.6 0.8 1.0
    python -m sim.sweep --param confirm_hits --values 3 6 9 --fires 6
    python -m sim.sweep --param lost_sec --values 0.5 1.0 1.5 2.5

--param 은 config/default.yaml 의 decision 아래 이름입니다.
표의 뜻: 성공률(진압 성공 / 시도), 확정까지 걸린 시간, 분사 시간, 분사량, 재조준 횟수 (모두 평균)
"""
import argparse
import random

from common.config import load_config

from .harness import VirtualRig


def run_once(cfg, seed: int, bias: float) -> dict | None:
    rig = VirtualRig(cfg=cfg, seed=seed, bias_deg=bias)
    rig.du.command({"action": "start"})
    rig.run(1.0)
    r = random.Random(seed)
    t0 = rig.world.t
    rig.world.add_fire(r.uniform(0.35, 1.15), r.uniform(0.35, 1.15), need_hit_sec=3.0)   # 3초 맞아야 꺼지는 불
    rig.run(80, until=lambda: bool(rig.events))
    if not rig.events:
        return None
    e = rig.events[0]
    return {"ok": e["result"] == "SUCCESS", "confirm": e["confirmed_at"] - t0, "spray": e["spray_sec"],
            "vol": e["volume_l"], "reaim": e["reaim_count"]}


def main() -> None:
    ap = argparse.ArgumentParser(description="조정 값 탐색")
    ap.add_argument("--param", required=True)
    ap.add_argument("--values", nargs="+", required=True)
    ap.add_argument("--fires", type=int, default=8, help="값마다 가상 화재 몇 건")
    ap.add_argument("--bias", type=float, default=8.0, help="노즐 조립 각도 오차(도)")
    a = ap.parse_args()
    base = load_config()
    if a.param not in base["decision"]:
        raise SystemExit(f"decision 에 없는 이름입니다: {a.param}\n쓸 수 있는 이름: {', '.join(base['decision'])}")
    kind = type(base["decision"][a.param])
    print(f"{a.param:<16}{'성공률':>8}{'확정(초)':>10}{'분사(초)':>10}{'분사량(L)':>11}{'재조준':>8}")
    for v in a.values:
        val = kind(float(v)) if kind in (int, float) else v
        cfg = load_config({"decision": {a.param: val}})
        rs = [run_once(cfg, 100 + i, a.bias) for i in range(a.fires)]
        done = [r for r in rs if r]
        if not done:
            print(f"{str(val):<16}{'0%':>8}   (한 건도 끝나지 않음)")
            continue
        avg = lambda k: sum(r[k] for r in done) / len(done)
        ok = sum(r["ok"] for r in done) / len(rs)
        print(f"{str(val):<16}{ok * 100:>7.0f}%{avg('confirm'):>10.2f}{avg('spray'):>10.2f}{avg('vol'):>11.3f}{avg('reaim'):>8.1f}")


if __name__ == "__main__":
    main()
