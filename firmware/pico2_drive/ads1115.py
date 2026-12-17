# ADS1115 16비트 4채널 ADC (MicroPython). 전압을 숫자로 바꿔 줍니다.
# 한 번에 한 채널씩 돌아가며 읽어 주 반복문을 오래 멈추지 않습니다.
import time

REG_CONV = 0x00
REG_CFG = 0x01


class ADS1115:
    def __init__(self, i2c, addr=0x48):
        self.i2c = i2c
        self.addr = addr
        self.volts = [0.0, 0.0, 0.0, 0.0]   # A0~A3 의 최근 전압
        self.ch = 0
        self.t = time.ticks_ms()
        self._start(0)

    def _start(self, ch):
        # 단발 변환 시작 | AINch 대 GND | ±4.096 V | 860 회/초 | 비교기 끔
        cfg = 0x8000 | ((4 + ch) << 12) | 0x0200 | 0x0100 | 0x00E0 | 0x0003
        self.i2c.writeto_mem(self.addr, REG_CFG, bytes([cfg >> 8, cfg & 0xFF]))

    def poll(self):
        """3 ms 이상 지났으면 결과를 읽고 다음 채널 변환을 시작합니다."""
        now = time.ticks_ms()
        if time.ticks_diff(now, self.t) < 3:
            return
        d = self.i2c.readfrom_mem(self.addr, REG_CONV, 2)
        raw = (d[0] << 8) | d[1]
        if raw > 32767:
            raw -= 65536
        self.volts[self.ch] = raw * 4.096 / 32768.0
        self.ch = (self.ch + 1) % 4
        self._start(self.ch)
        self.t = now
