"""TensorRT 엔진으로 바꾸기 — 반드시 '실행할 Jetson 위에서' 실행합니다(엔진은 만든 기기 전용).

    python -m ai.export.export_trt --weights best.pt            # best.engine 생성 (몇 분~십몇 분 걸림)
    python -m ai.export.export_trt --weights best.pt --no-half  # 반정밀도(FP16)를 끄고

TensorRT = NVIDIA GPU 에서 모델을 더 빨리 돌리도록 미리 변환해 두는 형식. half(FP16)는 숫자 정밀도를 반으로 줄여 속도를 높입니다.
"""
import argparse


def main() -> None:
    ap = argparse.ArgumentParser(description="TensorRT 변환")
    ap.add_argument("--weights", required=True)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--no-half", action="store_true")
    a = ap.parse_args()
    from ultralytics import YOLO

    path = YOLO(a.weights).export(format="engine", imgsz=a.imgsz, half=not a.no_half, device=0)
    print("=" * 60)
    print("엔진 파일:", path)
    print("속도 확인: python -m ai.eval.benchmark --weights", path)
    print("추론 서버: python -m ai.infer_server --weights", path, "--port 8101")


if __name__ == "__main__":
    main()
