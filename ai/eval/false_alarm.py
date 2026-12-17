"""비화재 시험 (요구사항 NFR-TS-002): 불이 '없는' 사진 폴더에서 모델이 불이라고 한 비율을 잽니다.

    python -m ai.eval.false_alarm --weights runs/fire_n/weights/best.pt --dir data/raw/nofire_test
    python -m ai.eval.false_alarm --weights runs/fire_n/weights/best.pt --dir data/raw/nofire_test --conf 0.25 0.35 0.45 0.55

- 폴더 안의 사진은 전부 '불 없음'으로 봅니다(라벨 불필요). 모니터에 재생한 불, 인쇄한 불 사진, 조명, 난방기, 수증기 등.
- 파일 이름 앞의 "세션이름__" 별로 나눠 보여 줍니다(extract_frames 가 붙인 이름).
- 여기서 재는 것은 '모델 단독'의 오경보율입니다. 실제 오분사는 열화상 교차 확인·실제 화염 판별이 한 번 더 거릅니다.
"""
import argparse
import csv
import time
from collections import defaultdict
from pathlib import Path

import cv2

from ..detector import load_detector


def main() -> None:
    ap = argparse.ArgumentParser(description="비화재 오경보율")
    ap.add_argument("--weights", required=True, help="가중치 파일 또는 color")
    ap.add_argument("--dir", required=True, help="불이 없는 사진 폴더")
    ap.add_argument("--conf", nargs="+", type=float, default=[0.45], help="신뢰도 하한(여러 개 가능)")
    ap.add_argument("--fire-class", default="fire")
    ap.add_argument("--out", default="runs/eval")
    a = ap.parse_args()
    files = sorted(p for p in Path(a.dir).iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not files:
        raise SystemExit(f"[멈춤] {a.dir} 에 사진이 없습니다.")
    confs = sorted(a.conf)
    det = load_detector(a.weights, conf=confs[0]) if a.weights != "color" else load_detector("color")
    best = {}                                   # 사진마다 '불' 박스의 최고 신뢰도
    for p in files:
        img = cv2.imread(str(p))
        if img is None:
            continue
        ds = [d.conf for d in det.detect(img) if d.cls == a.fire_class]
        best[p.name] = max(ds) if ds else 0.0
    sess = defaultdict(list)
    for name in best:
        sess[name.split("__")[0] if "__" in name else "(세션 이름 없음)"].append(name)
    rows = []
    print(f"모델 {a.weights} | 불 없는 사진 {len(best)}장 | 세션 {len(sess)}개")
    print(f"{'세션':<20}{'사진':>6}" + "".join(f"{'conf ' + format(c, '.2f'):>12}" for c in confs))
    for s in sorted(sess):
        line = f"{s:<20}{len(sess[s]):>6}"
        for c in confs:
            n = sum(1 for name in sess[s] if best[name] >= c)
            line += f"{n:>6}장{n / len(sess[s]) * 100:>4.0f}%"
            rows.append({"weights": a.weights, "session": s, "conf": c, "images": len(sess[s]), "alarms": n})
        print(line)
    line = f"{'전체':<20}{len(best):>6}"
    for c in confs:
        n = sum(1 for v in best.values() if v >= c)
        line += f"{n:>6}장{n / len(best) * 100:>4.0f}%"
    print(line)
    worst = sorted(best.items(), key=lambda kv: -kv[1])[:5]
    print("신뢰도가 가장 높았던 오경보 사진:", ", ".join(f"{n}({v:.2f})" for n, v in worst if v > 0) or "없음")
    print("목표: 오경보율 5% 이하. 모니터 재생 화염은 모델이 불로 보는 것이 자연스럽습니다(열화상 교차 확인이 거름).")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"false_alarm_{time.strftime('%m%d_%H%M')}.csv"
    with open(f, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("표 저장:", f)


if __name__ == "__main__":
    main()
