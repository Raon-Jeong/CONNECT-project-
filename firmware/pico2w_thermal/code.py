# 열화상 전송 보드 (Pico 2 W, CircuitPython)
# MLX90640(32x24) 온도 행렬을 읽어 Wi-Fi 로 Raspberry Pi 에 UDP 로 보냅니다.
# 준비물: CircuitPython 펌웨어(Pico 2 W 용), lib 폴더에 adafruit_mlx90640.mpy 와 adafruit_bus_device 폴더
# 설정은 같은 드라이브의 settings.toml 에 적습니다(settings.toml.example 참고).
import os
import struct
import time

import board
import busio
import socketpool
import wifi

import adafruit_mlx90640

CAM_ID = int(os.getenv("FLARE_CAM_ID", "1"))            # 1 = C1, 2 = C2
DEST_IP = os.getenv("FLARE_DEST_IP", "192.168.0.10")    # Raspberry Pi 주소
DEST_PORT = int(os.getenv("FLARE_DEST_PORT", "5005"))   # C1 5005, C2 5006

print("Wi-Fi 연결 중:", os.getenv("CIRCUITPY_WIFI_SSID"))
wifi.radio.connect(os.getenv("CIRCUITPY_WIFI_SSID"), os.getenv("CIRCUITPY_WIFI_PASSWORD"))
print("내 주소:", wifi.radio.ipv4_address)
pool = socketpool.SocketPool(wifi.radio)
sock = pool.socket(pool.AF_INET, pool.SOCK_DGRAM)

# GP4 = SDA, GP5 = SCL. MLX90640 은 빠른 I2C(400 kHz 이상)가 필요합니다.
i2c = busio.I2C(board.GP5, board.GP4, frequency=400000)
mlx = adafruit_mlx90640.MLX90640(i2c)
mlx.refresh_rate = adafruit_mlx90640.RefreshRate.REFRESH_4_HZ
print("MLX90640 일련번호:", [hex(i) for i in mlx.serial_number])

frame = [0.0] * 768
buf = bytearray(7 + 768)              # 머리 7바이트 + 온도 384칸(칸당 2바이트)
seq = 0
while True:
    try:
        mlx.getFrame(frame)
    except ValueError:
        continue                      # 가끔 읽기 실패가 납니다. 다시 읽으면 됩니다.
    seq = (seq + 1) & 0xFFFF
    # 한 프레임(768칸)을 반씩 나눠 두 번 보냅니다(UDP 한 묶음이 너무 크지 않게).
    # 머리: "FT", 카메라 번호, 프레임 번호, 몇 번째 조각, 전체 조각 수 / 온도는 0.01도 단위 정수
    for part in (0, 1):
        struct.pack_into("<2sBHBB", buf, 0, b"FT", CAM_ID, seq, part, 2)
        base = part * 384
        for k in range(384):
            struct.pack_into("<h", buf, 7 + 2 * k, max(-32000, min(32000, int(frame[base + k] * 100))))
        try:
            sock.sendto(buf, (DEST_IP, DEST_PORT))
        except OSError as e:
            print("전송 실패:", e)
    if seq % 20 == 0:
        print("프레임", seq, "최고", round(max(frame), 1), "도 / 최저", round(min(frame), 1), "도")
    time.sleep(0.01)
