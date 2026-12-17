"""모델 평가 (요구사항 NFR-TS-001/002). 여러 가중치를 한 번에 넣으면 비교표가 나옵니다.

    python -m ai.eval.evaluate --weights runs/fire_n/weights/best.pt runs/fire_m/weights/best.pt \\
        --data data/datasets/fire_v1/data.yaml --conf 0.45

두 가지를 잽니다.
 ① 박스 단위(시험 세트): 정밀도·재현율·mAP50 — 논문·보고서에서 쓰는 표준 지표
 ② 사진 단위(시험 세트): '이 사진에 불이 있다/없다'를 맞혔는가
      재현율   = 불이 있는 사진 중 불을 찾은 비율          (목표 0.80 이상, 최종 0.90)
      정밀도   = 불이라고 한 사진 중 실제로 불이 있던 비율  (목표 0.80 이상)
      오경보율 = 불이 없는 사진 중 불이라고 한 비율          (목표 5% 이하)
반드시 '학습에 쓰지 않은' 시험 세트로 평가합니다(멘토링 지적 사항).
"""
import argparse
import csv
import time
from pathlib import Path

import yaml


def image_level(model, img_dir: Path, lab_dir: Path, fire_ids: set, conf: float, imgsz: int) -> dict:
    tp = fp = fn = tn = 0
    misses, alarms = [], []
    files = sorted(p for p in img_dir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    for p in files:
        lab = lab_dir / (p.stem + ".txt")
        gt = any(int(ln.split()[0]) in fire_ids for ln in lab.read_text().splitlines() if ln.strip()) if lab.exists() else False
        r = model.predict(str(p), conf=conf, imgsz=imgsz, verbose=False)[0]
        pred = any(int(c) in fire_ids for c in r.boxes.cls.tolist())
        if gt and pred:
            tp += 1
        elif gt:
            fn += 1
            misses.append(p.name)
        elif pred:
            fp += 1
            alarms.append(p.name)
        else:
            tn += 1
    return {"n": len(files), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "recall": tp / (tp + fn) if tp + fn else float("nan"),
            "precision": tp / (tp + fp) if tp + fp else float("nan"),
            "false_alarm": fp / (fp + tn) if fp + tn else float("nan"), "misses": misses, "alarms": alarms}


def main() -> None:
    ap = argparse.ArgumentParser(description="모델 평가·비교")
    ap.add_argument("--weights", nargs="+", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--split", default="test")
    ap.add_argument("--conf", type=float, default=0.45, help="판단부가 쓰는 신뢰도 하한(config 의 conf_fire)")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--fire-class", default="fire", help="'불'로 보는 클래스 이름")
    ap.add_argument("--out", default="runs/eval")
    a = ap.parse_args()
    from ultralytics import YOLO

    cfg = yaml.safe_load(open(a.data, encoding="utf-8"))
    root = Path(cfg["path"])
    img_dir, lab_dir = root / "images" / a.split, root / "labels" / a.split
    fire_ids = {int(k) for k, v in cfg["names"].items() if v == a.fire_class}
    rows = []
    for w in a.weights:
        model = YOLO(w)
        m = model.val(data=a.data, split=a.split, imgsz=a.imgsz, verbose=False)
        il = image_level(model, img_dir, lab_dir, fire_ids, a.conf, a.imgsz)
        rows.append({"weights": w, "box_precision": m.box.mp, "box_recall": m.box.mr, "mAP50": m.box.map50,
                     "img_recall": il["recall"], "img_precision": il["precision"], "false_alarm": il["false_alarm"],
                     "n_images": il["n"], "tp": il["tp"], "fp": il["fp"], "fn": il["fn"], "tn": il["tn"],
                     "ms_per_image": m.speed.get("inference", float("nan"))})
        print(f"\n[{w}] 놓친 사진 {len(il['misses'])}장, 오경보 사진 {len(il['alarms'])}장")
        for name in il["misses"][:5]:
            print("   놓침:", name)
        for name in il["alarms"][:5]:
            print("   오경보:", name)
    print("\n" + "=" * 100)
    print(f"{'모델':<36}{'박스 정밀도':>10}{'박스 재현율':>10}{'mAP50':>8}{'사진 재현율':>10}{'사진 정밀도':>10}{'오경보율':>9}{'ms/장':>8}")
    for r in rows:
        print(f"{r['weights'][-36:]:<36}{r['box_precision']:>12.3f}{r['box_recall']:>12.3f}{r['mAP50']:>8.3f}"
              f"{r['img_recall']:>12.3f}{r['img_precision']:>12.3f}{r['false_alarm'] * 100:>9.1f}%{r['ms_per_image']:>8.1f}")
    print(f"목표(1차): 재현율·정밀도 0.80 이상, 오경보율 5% 이하  (신뢰도 하한 {a.conf}, 시험 세트 {rows[0]['n_images']}장)")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"compare_{time.strftime('%m%d_%H%M')}.csv"
    with open(f, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("비교표 저장:", f)


if __name__ == "__main__":
    main()
