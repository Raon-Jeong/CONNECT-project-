"""좌표 맞춤 도구: 화면에서 기준점을 마우스로 찍어 변환 파일을 만듭니다 (FR-CT-009, 유스케이스 FLARE_600).

① 화면 → 바닥 (카메라마다 1회)
    python -m vision.click_calib --cam C1 --src "rtsp://아이디:비번@192.168.0.21:554/stream2"
    python -m vision.click_calib --cam C1 --src 사진.jpg
   바닥 격자 표적판의 교차점 9곳(기본)을 안내하는 순서대로 클릭 → data/calib/H_C1.json

② 열화상 칸 → 화면 (카메라마다 1회, 가열 표식 4곳 이상)
    python -m vision.click_calib --cam C1 --thermal --src 사진.jpg --thermal-npy thermal_C1.npy
   왼쪽(열화상)에서 뜨거운 표식을 찍고, 오른쪽(RGB)에서 같은 표식을 찍기를 번갈아 → data/calib/Hir_C1.json

키: u = 마지막 점 취소, Enter = 끝내고 저장, q = 저장하지 않고 나가기
"""
import argparse

import cv2
import numpy as np

from common.config import DATA_DIR, load_config
from sim.render import thermal_to_bgr

from .homography import fit_homography, reprojection_error, save_h


def grab(src, size):
    if isinstance(src, str) and src.lower().endswith((".jpg", ".jpeg", ".png", ".bmp")):
        img = cv2.imread(src)
    else:
        cap = cv2.VideoCapture(int(src) if str(src).isdigit() else src)
        img = None
        for _ in range(15):                 # 처음 몇 장은 버림(카메라가 밝기를 맞추는 중)
            ok, f = cap.read()
            if ok:
                img = f
        cap.release()
    if img is None:
        raise SystemExit("영상을 읽지 못했습니다. --src 를 확인하세요.")
    return cv2.resize(img, size, interpolation=cv2.INTER_AREA)


def click_points(win: str, img: np.ndarray, prompts: list[str]) -> list:
    pts = []

    def on_mouse(ev, x, y, flags, param):
        if ev == cv2.EVENT_LBUTTONDOWN and len(pts) < len(prompts):
            pts.append((float(x), float(y)))

    cv2.namedWindow(win)
    cv2.setMouseCallback(win, on_mouse)
    while True:
        view = img.copy()
        for i, (x, y) in enumerate(pts):
            cv2.circle(view, (int(x), int(y)), 4, (0, 255, 0), -1)
            cv2.putText(view, str(i + 1), (int(x) + 6, int(y) - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
        msg = prompts[len(pts)] if len(pts) < len(prompts) else "Enter = save"
        cv2.putText(view, f"{len(pts) + 1}/{len(prompts)}: {msg}", (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
        cv2.imshow(win, view)
        k = cv2.waitKey(30) & 0xFF
        if k == ord("u") and pts:
            pts.pop()
        elif k == 13 and len(pts) >= 4:
            break
        elif k == ord("q"):
            raise SystemExit("저장하지 않고 나갑니다.")
    cv2.destroyWindow(win)
    return pts


def main() -> None:
    cfg = load_config()
    ap = argparse.ArgumentParser(description="좌표 맞춤(클릭)")
    ap.add_argument("--cam", required=True, choices=list(cfg["cameras"]))
    ap.add_argument("--src", default=None, help="RTSP 주소·영상 파일·사진·웹캠 번호. 비우면 설정의 rtsp")
    ap.add_argument("--points", default=None, help='바닥 기준점(m) "x,y;x,y;..." 비우면 격자 9곳')
    ap.add_argument("--thermal", action="store_true", help="열화상 정합 모드")
    ap.add_argument("--thermal-npy", default=None, help="열화상 온도 행렬 파일(.npy, 24x32)")
    a = ap.parse_args()
    size = (cfg["image"]["width"], cfg["image"]["height"])
    src = a.src or cfg["cameras"][a.cam]["rtsp"]
    rgb = grab(src, size)
    out = DATA_DIR / "calib"

    if not a.thermal:
        W, D = cfg["site"]["room"]["width"], cfg["site"]["room"]["depth"]
        floor = ([tuple(float(v) for v in p.split(",")) for p in a.points.split(";")] if a.points
                 else [(W * i / 4, D * j / 4) for i in (1, 2, 3) for j in (1, 2, 3)])
        px = click_points(f"{a.cam}: floor points", rgb, [f"floor ({x:.2f}, {y:.2f}) m" for x, y in floor])
        floor = floor[:len(px)]
        H = fit_homography(px, floor)
        err = reprojection_error(H, px, floor)
        save_h(out / f"H_{a.cam}.json", H, f"{len(px)} points, error {err:.3f} m")
        print(f"저장: {out / f'H_{a.cam}.json'}  기준점 {len(px)}개, 평균 오차 {err * 100:.1f} cm (3 cm 이하면 양호)")
    else:
        if not a.thermal_npy:
            raise SystemExit("--thermal-npy 로 열화상 온도 행렬 파일을 주세요(판단부가 data/thermal_C1.npy 로 저장해 둡니다).")
        t = np.load(a.thermal_npy)
        timg = thermal_to_bgr(t, scale=20)
        n = 6
        tp = click_points("thermal: hot markers", timg, [f"hot marker {i + 1}" for i in range(n)])
        rp = click_points("rgb: same markers", rgb, [f"same marker {i + 1}" for i in range(len(tp))])
        tp = [(x / 20.0, y / 20.0) for x, y in tp[:len(rp)]]
        H = fit_homography(tp, rp)
        err = float(np.mean(np.linalg.norm(cv2.perspectiveTransform(np.float64(tp).reshape(-1, 1, 2), H).reshape(-1, 2) - np.float64(rp), axis=1)))
        save_h(out / f"Hir_{a.cam}.json", H, f"{len(rp)} markers, error {err:.1f} px")
        print(f"저장: {out / f'Hir_{a.cam}.json'}  표식 {len(rp)}개, 평균 오차 {err:.1f} 픽셀 (20 픽셀 이하면 양호)")


if __name__ == "__main__":
    main()
