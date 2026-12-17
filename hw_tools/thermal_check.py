"""열화상 전송 보드(Pico 2 W)가 보내는 온도 행렬을 받아 확인합니다.

    python -m hw_tools.thermal_check --port 5005                 # 1초마다 최저·최고 온도와 글자 그림
    python -m hw_tools.thermal_check --port 5005 --save data/thermal_C1.npy   # 한 장 저장(좌표 맞춤용)
    python -m hw_tools.thermal_check --port 5005 --fake          # 보드 없이 가짜 프레임을 스스로 보내 수신부만 확인
"""
import argparse
import socket
import time

import numpy as np

from backend.rpi.sources import ThermalReceiver, pack_thermal

SHADES = " .:-=+*#%@"


def main() -> None:
    ap = argparse.ArgumentParser(description="열화상 수신 확인")
    ap.add_argument("--port", type=int, default=5005)
    ap.add_argument("--sec", type=float, default=10)
    ap.add_argument("--save", default=None)
    ap.add_argument("--fake", action="store_true")
    a = ap.parse_args()
    rx = ThermalReceiver(a.port)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if a.fake else None
    print(f"UDP 포트 {a.port} 에서 기다리는 중... (방화벽이 막으면 아무것도 오지 않습니다)")
    t_end, seq, n = time.time() + a.sec, 0, 0
    while time.time() < t_end:
        if tx:
            t = np.full((24, 32), 23.0, np.float32)
            t[8:11, 20:23] = 180.0
            seq += 1
            for p in pack_thermal(1, seq, t):
                tx.sendto(p, ("127.0.0.1", a.port))
        time.sleep(1.0)
        t = rx.read()
        if t is None:
            print("  아직 받은 프레임 없음")
            continue
        n += 1
        iy, ix = np.unravel_index(int(np.argmax(t)), t.shape)
        print(f"  최저 {t.min():6.1f} 도 / 최고 {t.max():6.1f} 도 (가장 뜨거운 칸: 가로 {ix}, 세로 {iy})")
        if n == 1 or a.fake:
            lo, hi = float(t.min()), max(float(t.max()), float(t.min()) + 1)
            for row in t[::2]:
                print("   " + "".join(SHADES[int((v - lo) / (hi - lo) * 9)] for v in row))
        if a.save:
            np.save(a.save, t)
            print("저장:", a.save)
            break
    rx.close()
    if n == 0:
        print("받은 프레임이 없습니다. ① 보드의 FLARE_DEST_IP 가 이 컴퓨터 주소인지 ② 같은 공유기인지 ③ 포트 번호가 같은지 확인하세요.")


if __name__ == "__main__":
    main()
