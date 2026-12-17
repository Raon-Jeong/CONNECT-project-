# PCA9685 16채널 PWM 드라이버 (MicroPython). 서보 4개를 I2C 선 2가닥으로 제어합니다.
import time

MODE1 = 0x00
MODE2 = 0x01
PRESCALE = 0xFE
LED0 = 0x06


class PCA9685:
    def __init__(self, i2c, addr=0x40, freq=50, osc_hz=25000000):
        self.i2c = i2c
        self.addr = addr
        self.freq = freq
        self.osc = osc_hz
        self._w(MODE1, 0x10)                       # 잠자기(주파수는 잠잘 때만 바꿀 수 있음)
        pre = int(round(osc_hz / (4096.0 * freq))) - 1
        self._w(PRESCALE, pre)
        self._w(MODE2, 0x04)                       # 출력 방식: 토템폴
        self._w(MODE1, 0x20)                       # 깨우기 + 주소 자동 증가, ALLCALL 끔
        time.sleep_ms(5)
        self._w(MODE1, 0xA0)                       # 재시작
        self.all_off()

    def _w(self, reg, val):
        self.i2c.writeto_mem(self.addr, reg, bytes([val]))

    def set_us(self, ch, us):
        """채널 ch 에 폭 us(마이크로초)짜리 펄스를 50 Hz 로 내보냅니다."""
        ticks = int(us * 4096 * self.freq / 1000000)
        ticks = max(0, min(4095, ticks))
        self.i2c.writeto_mem(self.addr, LED0 + 4 * ch, bytes([0, 0, ticks & 0xFF, ticks >> 8]))

    def off(self, ch):
        """채널 출력을 끕니다(서보가 힘을 풉니다)."""
        self.i2c.writeto_mem(self.addr, LED0 + 4 * ch, bytes([0, 0, 0, 0x10]))

    def all_off(self):
        for ch in range(16):
            self.off(ch)
