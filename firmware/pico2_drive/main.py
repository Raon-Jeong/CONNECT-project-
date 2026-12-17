# Pico 2 구동 제한부 주 프로그램 (MicroPython)
# Pico 에 main.py 라는 이름으로 저장하면 전원이 들어올 때마다 자동으로 실행됩니다.
# 함께 저장할 파일: drive_config.py, drive_core.py, pca9685.py, ads1115.py
import json
import select
import sys
import time

from machine import I2C, PWM, Pin

import drive_config as cfg
from ads1115 import ADS1115
from drive_core import DriveCore
from pca9685 import PCA9685


class PicoHAL:
    """DriveCore 가 시키는 일을 실제 핀으로 옮기는 '하드웨어 창구'."""

    def __init__(self):
        self.led = Pin("LED", Pin.OUT)
        # 출력은 가장 먼저 '꺼짐'으로 만들어 둡니다(전원 직후 밸브·펌프가 켜지는 일 방지).
        self.valves = {}
        for name in cfg.PIN_VALVES:
            self.valves[name] = Pin(cfg.PIN_VALVES[name], Pin.OUT, value=0)
        self.pump_a = Pin(cfg.PIN_PUMP_A, Pin.OUT, value=0)
        self.pump_b = PWM(Pin(cfg.PIN_PUMP_B))
        self.pump_b.freq(cfg.PUMP_PWM_HZ)
        self.pump_b.duty_u16(0)
        self.wdt = Pin(cfg.PIN_WDT, Pin.OUT, value=0)
        self.oe = Pin(cfg.PIN_OE, Pin.OUT, value=1) if cfg.USE_OE_PIN else None

        self.i2c = I2C(0, sda=Pin(cfg.PIN_I2C_SDA), scl=Pin(cfg.PIN_I2C_SCL), freq=cfg.I2C_FREQ)
        self.found = self.i2c.scan()
        self.pca = None
        self.ads = None
        if cfg.ADDR_PCA9685 in self.found:
            self.pca = PCA9685(self.i2c, cfg.ADDR_PCA9685, cfg.SERVO_HZ, cfg.PCA_OSC_HZ)
        if cfg.ADDR_ADS1115 in self.found:
            self.ads = ADS1115(self.i2c, cfg.ADDR_ADS1115)

        self.cnt = [0, 0]
        Pin(cfg.PIN_FLOW_A, Pin.IN).irq(trigger=Pin.IRQ_RISING, handler=self._irq_a)
        Pin(cfg.PIN_FLOW_B, Pin.IN).irq(trigger=Pin.IRQ_RISING, handler=self._irq_b)
        self.lv_low = Pin(cfg.PIN_LEVEL_LOW, Pin.IN, Pin.PULL_UP)
        self.lv_high = Pin(cfg.PIN_LEVEL_HIGH, Pin.IN, Pin.PULL_UP)
        self.k1 = Pin(cfg.PIN_K1, Pin.IN, Pin.PULL_UP)
        self.ac = Pin(cfg.PIN_AC, Pin.IN, Pin.PULL_UP)
        self.servo_on = {}

    def hw_info(self):
        return {"i2c": [hex(x) for x in self.found], "pca9685": self.pca is not None, "ads1115": self.ads is not None}

    def _irq_a(self, pin):
        self.cnt[0] += 1

    def _irq_b(self, pin):
        self.cnt[1] += 1

    # ---- 시간
    def now(self):
        return time.ticks_ms()

    def diff(self, a, b):
        return time.ticks_diff(a, b)

    def new_session(self):
        return (time.ticks_us() & 0x7FFF) + 1

    # ---- 출력
    def set_servo_us(self, ch, us):
        if self.pca:
            if self.oe:
                self.oe.value(0)
            self.pca.set_us(ch, us)
            self.servo_on[ch] = True

    def servo_release(self, ch):
        if self.pca and self.servo_on.get(ch):
            self.pca.off(ch)
            self.servo_on[ch] = False

    def set_valve(self, name, on):
        self.valves[name].value(1 if on else 0)

    def set_pump_a(self, on):
        self.pump_a.value(1 if on else 0)

    def set_pump_b(self, duty):
        self.pump_b.duty_u16(int(65535 * duty))

    def wdt_pulse(self):
        self.wdt.value(1)
        time.sleep_ms(1)
        self.wdt.value(0)

    # ---- 입력
    def flow_counts(self):
        return self.cnt[0], self.cnt[1]

    def pressures(self):
        if not self.ads:
            return (0.0, 0.0)
        r = []
        for k in (0, 1):
            v = self.ads.volts[k] * cfg.DIV_PRESSURE
            r.append(max(0.0, (v - 0.5) / 4.0 * cfg.PRESSURE_FULL_MPA))
        return (r[0], r[1])

    def voltages(self):
        if not self.ads:
            return (0.0, 0.0)
        return (self.ads.volts[2] * cfg.DIV_VOLT, self.ads.volts[3] * cfg.DIV_VOLT)

    def level_ok(self):
        return (not cfg.HAS_LEVEL_SENSORS) or self.lv_low.value() == cfg.LEVEL_LOW_OK_VALUE

    def level_high(self):
        return cfg.HAS_LEVEL_SENSORS and self.lv_high.value() == cfg.LEVEL_HIGH_ON_VALUE

    def k1_on(self):
        return (not cfg.HAS_K1_SENSE) or self.k1.value() == cfg.K1_ON_VALUE

    def ac_on(self):
        return self.ac.value() == cfg.AC_ON_VALUE


def main():
    hal = PicoHAL()
    core = DriveCore(hal, cfg)
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN)
    buf = ""
    print(json.dumps({"t": "boot", "fw": cfg.FW_VERSION, "i2c": [hex(a) for a in hal.found],
                      "pca9685": hal.pca is not None, "ads1115": hal.ads is not None}))
    t_led = time.ticks_ms()
    while True:
        # 1) 판단부가 보낸 글자를 모아 한 줄이 되면 처리
        while poll.poll(0):
            ch = sys.stdin.read(1)
            if ch == "\n" or ch == "\r":
                if buf:
                    for r in core.handle_line(buf):
                        print(json.dumps(r))
                    buf = ""
            else:
                buf += ch
                if len(buf) > 400:
                    buf = ""
        # 2) 센서 읽기, 출력 갱신, 상태 보고
        if hal.ads:
            hal.ads.poll()
        for r in core.tick():
            print(json.dumps(r))
        # 3) 보드 LED: 정상은 0.5초마다 깜박, 고장은 빠르게 깜박
        period = 100 if (core.hard or core.fault) else 500
        if time.ticks_diff(time.ticks_ms(), t_led) >= period:
            t_led = time.ticks_ms()
            hal.led.toggle()
        time.sleep_ms(2)


main()
