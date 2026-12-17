"""실제 화염 판별의 기준 값을 정하는 도구 (담당: 조찬웅).

실제 불 영상과 가짜 불 영상(모니터 재생, 인쇄물)을 넣어, 판별에 쓰는 두 숫자가 어떻게 다른지 봅니다.
    motion  = 연속 프레임 사이 변화량(작으면 '사진')
    repeat  = 예전 장면과 얼마나 같은지(작으면 '반복 재생 영상')

    python -m vision.tune_flame --real 촬영/알코올램프_01.mp4 촬영/알코올램프_02.mp4 --fake 촬영/모니터재생_01.mp4 촬영/인쇄물_01.mp4
    python -m vision.tune_flame --real ... --fake ... --weights runs/fire_n/weights/best.pt     # 색상 검출기 대신 학습한 모델로 박스를 잡음

출력의 '추천 기준'을 vision/flame_verify.py 의 FlameVerifier 기본값(static_p90, repeat_diff)에 반영합니다.
"""
import argparse

import cv2
import numpy as np

from ai.detector import load_detector

from .flame_verify import FlameVerifier, roi_signature


def measure(path: str, det, fps_step: int = 3, max_frames: int = 300) -> dict:
    cap = cv2.VideoCapture(path)
    v = FlameVerifier(use_thermal=False)
    motions, repeats, verdicts, n, i = [], [], [], 0, 0
    while n < max_frames:
        ok, f = cap.read()
        if not ok:
            break
        i += 1
        if i % fps_step:
            continue                                   # 약 10 FPS 로 맞춰 봄(30 FPS 영상 기준 3장에 1장)
        f = cv2.resize(f, (640, 360))
        fires = [d for d in det.detect(f) if d.cls == "fire"]
        if not fires:
            continue
        d = max(fires, key=lambda d: d.area)
        verdicts.append(v.update(roi_signature(f, (d.x1, d.y1, d.x2, d.y2)), True))
        motions.append(v.last["motion_p90"])
        if v.last["repeat_min"] < 90:
            repeats.append(v.last["repeat_min"])
        n += 1
    cap.release()
    return {"path": path, "frames": n, "motion": float(np.median(motions)) if motions else float("nan"),
            "repeat": float(np.min(repeats)) if repeats else float("nan"),
            "final": verdicts[-1] if verdicts else "검출 없음"}


def main() -> None:
    ap = argparse.ArgumentParser(description="화염 판별 기준 값 측정")
    ap.add_argument("--real", nargs="*", default=[], help="실제 불 영상들")
    ap.add_argument("--fake", nargs="*", default=[], help="가짜 불 영상들(모니터 재생·인쇄물)")
    ap.add_argument("--weights", default="color")
    a = ap.parse_args()
    det = load_detector(a.weights)
    rows = [("실제", measure(p, det)) for p in a.real] + [("가짜", measure(p, det)) for p in a.fake]
    print(f"{'구분':<5}{'영상':<40}{'프레임':>6}{'motion':>9}{'repeat':>9}  판별")
    for kind, r in rows:
        print(f"{kind:<5}{r['path'][-40:]:<40}{r['frames']:>6}{r['motion']:>9.1f}{r['repeat']:>9.1f}  {r['final']}")
    real_m = [r["motion"] for k, r in rows if k == "실제" and r["frames"]]
    fake_m = [r["motion"] for k, r in rows if k == "가짜" and r["frames"]]
    if real_m and fake_m:
        lo, hi = max(fake_m), min(real_m)
        print(f"\n가짜 영상의 motion 최대 {lo:.1f} / 실제 영상의 motion 최소 {hi:.1f}")
        if lo < hi:
            print(f"추천 기준 static_p90 = {(lo + hi) / 2:.1f} (두 값의 가운데)")
        else:
            print("두 무리가 겹칩니다 → motion 만으로는 구분이 안 됩니다. 열화상 교차 확인에 의존해야 하며, 촬영 조건(거리·밝기)을 바꿔 다시 재 보세요.")


if __name__ == "__main__":
    main()
