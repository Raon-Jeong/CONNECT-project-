"""추론 속도 재기 (요구사항 NFR-DV-001: 10 FPS 이상). 실제로 돌릴 기기(Jetson, PC)에서 실행합니다.

    python -m ai.eval.benchmark --weights color
    python -m ai.eval.benchmark --weights runs/fire_n/weights/best.pt best.engine --image 시험사진.jpg
"""
import argparse

import cv2
import numpy as np

from ..detector import load_detector, measure_fps


def main() -> None:
    ap = argparse.ArgumentParser(description="추론 속도")
    ap.add_argument("--weights", nargs="+", default=["color"])
    ap.add_argument("--image", default=None)
    ap.add_argument("--n", type=int, default=50)
    a = ap.parse_args()
    img = cv2.imread(a.image) if a.image else np.random.default_rng(0).integers(0, 255, (360, 640, 3), dtype=np.uint8)
    img = cv2.resize(img, (640, 360))
    print(f"{'모델':<44}{'1장 처리(ms)':>14}{'FPS':>8}  카메라 2대 기준 FPS")
    for w in a.weights:
        fps = measure_fps(load_detector(w), img, a.n)
        print(f"{w[-44:]:<44}{1000 / fps:>14.1f}{fps:>8.1f}  {fps / 2:>6.1f}  {'통과' if fps / 2 >= 10 else '미달(10 FPS 필요)'}")


if __name__ == "__main__":
    main()
