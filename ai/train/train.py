"""YOLO26 전이학습 (기획서: YOLO26n 기본, 성능이 부족하면 YOLO26m — 둘 다 학습해 비교).

    python -m ai.train.train --data data/datasets/fire_v1/data.yaml --model n --epochs 80 --name fire_n
    python -m ai.train.train --data data/datasets/fire_v1/data.yaml --model m --epochs 80 --name fire_m
    python -m ai.train.train --data data/datasets/landing_v1/data.yaml --model n --epochs 80 --name landing_n

전이학습 = 이미 일반 사물을 배운 모델(yolo26n.pt)에서 출발해 우리 데이터(불꽃·연기)만 추가로 가르치는 것.
GPU 가 없으면 매우 느립니다 → Google Colab 에서 ai/train/colab_train.ipynb 를 쓰세요.
결과: runs/<이름>/weights/best.pt (검증 성적이 가장 좋았던 가중치)
"""
import argparse


def main() -> None:
    ap = argparse.ArgumentParser(description="YOLO26 학습")
    ap.add_argument("--data", required=True, help="data.yaml 경로")
    ap.add_argument("--model", default="n", choices=["n", "s", "m"], help="모델 크기")
    ap.add_argument("--epochs", type=int, default=80, help="데이터 전체를 몇 바퀴 볼지")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=16, help="한 번에 보는 사진 수(메모리 부족 오류가 나면 8로)")
    ap.add_argument("--name", default="fire_n")
    ap.add_argument("--device", default=None, help="0 = 첫 번째 GPU, cpu = CPU")
    a = ap.parse_args()
    from ultralytics import YOLO

    model = YOLO(f"yolo26{a.model}.pt")           # 처음 실행 때 자동으로 내려받음
    model.train(data=a.data, epochs=a.epochs, imgsz=a.imgsz, batch=a.batch, patience=20,
                project="runs", name=a.name, exist_ok=True, seed=0, device=a.device)
    m = model.val(data=a.data, split="val", imgsz=a.imgsz)
    print("=" * 60)
    print(f"학습 끝: runs/{a.name}/weights/best.pt")
    print(f"검증 성적: 정밀도 {m.box.mp:.3f}, 재현율 {m.box.mr:.3f}, mAP50 {m.box.map50:.3f}, mAP50-95 {m.box.map:.3f}")
    print("다음: python -m ai.eval.evaluate --weights runs/%s/weights/best.pt --data %s" % (a.name, a.data))


if __name__ == "__main__":
    main()
