"""IP 카메라(RTSP) 연결 확인과 촬영.

    python -m hw_tools.cam_check --src "rtsp://아이디:비번@192.168.0.21:554/stream2"            # 연결·해상도·속도 확인 + 사진 1장
    python -m hw_tools.cam_check --src "rtsp://..." --record 촬영/복도_낮_01.mp4 --sec 60     # 영상 녹화(학습 데이터 촬영)

stream1 = 고화질, stream2 = 저화질(가볍고 끊김이 적음). 판단부는 640 픽셀로 줄여 쓰므로 stream2 로도 충분합니다.
"""
import argparse
import time
from pathlib import Path

import cv2


def main() -> None:
    ap = argparse.ArgumentParser(description="카메라 확인·녹화")
    ap.add_argument("--src", required=True, help="RTSP 주소, 웹캠 번호(0), 또는 영상 파일")
    ap.add_argument("--sec", type=float, default=5.0)
    ap.add_argument("--snapshot", default="cam_snapshot.jpg")
    ap.add_argument("--record", default=None, help="녹화할 mp4 파일 이름")
    a = ap.parse_args()
    cap = cv2.VideoCapture(int(a.src) if a.src.isdigit() else a.src)
    if not cap.isOpened():
        raise SystemExit("카메라에 연결하지 못했습니다.\n  ① 주소(IP)·아이디·비밀번호 ② 카메라와 같은 공유기인지 ③ Tapo 앱에서 '카메라 계정'을 만들었는지 확인하세요.")
    vw, n, t0, last = None, 0, time.time(), None
    while time.time() - t0 < a.sec:
        ok, f = cap.read()
        if not ok:
            break
        n, last = n + 1, f
        if a.record:
            if vw is None:
                Path(a.record).parent.mkdir(parents=True, exist_ok=True)
                vw = cv2.VideoWriter(a.record, cv2.VideoWriter_fourcc(*"mp4v"), 15, (f.shape[1], f.shape[0]))
            vw.write(f)
    cap.release()
    if vw:
        vw.release()
    if last is None:
        raise SystemExit("연결은 됐지만 영상이 오지 않습니다. stream1 대신 stream2 로 바꿔 보세요.")
    dt = time.time() - t0
    print(f"해상도 {last.shape[1]} x {last.shape[0]}, {n}장 / {dt:.1f}초 = {n / dt:.1f} FPS")
    if a.record:
        print("녹화 저장:", a.record)
    else:
        cv2.imwrite(a.snapshot, last)
        print("사진 저장:", a.snapshot, "(열어서 화면이 정상인지 확인)")


if __name__ == "__main__":
    main()
