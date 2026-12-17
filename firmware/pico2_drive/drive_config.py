# Pico 2 구동 제한부 설정 (MicroPython 과 PC 파이썬 양쪽에서 읽습니다)
# 숫자를 바꾸면 Pico 에 이 파일을 다시 저장해야 적용됩니다.
FW_VERSION = "1.0.0"

# ---------------- 핀 (GP 번호) — 회로설계서 M3 핀 배치와 같음 ----------------
PIN_I2C_SDA = 4          # I2C0 SDA  → PCA9685, ADS1115
PIN_I2C_SCL = 5          # I2C0 SCL
PIN_PUMP_A = 6           # 펌프 A (스프링클러) MOSFET
PIN_PUMP_B = 7           # 펌프 B (직분사, PWM) MOSFET
PIN_VALVES = {"vs1": 8, "vj1": 9, "vs2": 10, "vj2": 11}   # 밸브 MOSFET
PIN_OE = 14              # PCA9685 OE (일반 PCA9685 보드에만 있음)
USE_OE_PIN = False       # M5Stack SERVO2 는 OE 단자가 밖으로 나와 있지 않아 False
PIN_WDT = 15             # 외부 watchdog(TPS3430) WDI 로 가는 펄스
PIN_FLOW_A = 16          # 유량 센서 A 펄스 (5 V → 3.3 V 분압 후)
PIN_FLOW_B = 17          # 유량 센서 B 펄스
PIN_LEVEL_LOW = 18       # 수위 하한 플로트 (내부 풀업)
PIN_LEVEL_HIGH = 19      # 수위 상한 플로트
PIN_K1 = 26              # 접촉기 K1 상태 (포토커플러)
PIN_AC = 27              # 상용 전원 유무 (포토커플러)

I2C_FREQ = 100000
ADDR_PCA9685 = 0x40
ADDR_ADS1115 = 0x48
PCA_OSC_HZ = 25000000    # PCA9685 내부 발진기. 서보 각도가 일정 비율로 틀리면 이 값을 보정

# ---------------- 입력 신호의 뜻 (배선에 따라 0/1 이 뒤집힐 수 있어 여기서 맞춤) ----------------
LEVEL_LOW_OK_VALUE = 0   # 하한 플로트가 물에 떠 있을 때(물 있음) 핀 값
LEVEL_HIGH_ON_VALUE = 0  # 상한 플로트가 물에 떠 있을 때(가득) 핀 값
K1_ON_VALUE = 0          # 접촉기가 붙어 구동 전원이 있을 때 핀 값 (포토커플러가 켜져 0)
AC_ON_VALUE = 0          # 상용 전원이 있을 때 핀 값
HAS_LEVEL_SENSORS = True # 수위 스위치를 아직 안 달았으면 False (항상 '물 있음'으로 봄)
HAS_K1_SENSE = True      # K1 상태 감지를 아직 안 달았으면 False (항상 '투입'으로 봄)

# ---------------- 서보 ----------------
SERVO_HZ = 50
SERVO_MIN_US = 500
SERVO_MAX_US = 2500
SERVO_SPEED_DPS = 120.0  # 이동 속도 제한 (도/초)
# 노즐별: 채널, 허용 각, 0도일 때 펄스(us), 1도당 펄스(us), 방향(+1/-1)
# 180도 서보(500~2500 us)는 1도당 11.11 us, 270도 서보는 7.41 us
NOZZLES = {
    1: {"pan_ch": 0, "tilt_ch": 1, "pan_min": -90.0, "pan_max": 90.0, "tilt_min": 0.0, "tilt_max": 55.0,
        "pan_zero_us": 1500, "tilt_zero_us": 1500, "pan_us_per_deg": 11.11, "tilt_us_per_deg": 11.11,
        "pan_dir": 1, "tilt_dir": 1, "tilt_home": 0.0},
    2: {"pan_ch": 2, "tilt_ch": 3, "pan_min": -90.0, "pan_max": 90.0, "tilt_min": 0.0, "tilt_max": 55.0,
        "pan_zero_us": 1500, "tilt_zero_us": 1500, "pan_us_per_deg": 11.11, "tilt_us_per_deg": 11.11,
        "pan_dir": 1, "tilt_dir": 1, "tilt_home": 0.0},
}

# ---------------- 구동 제한값 (요구사항 FR-SF-003) ----------------
CMD_TTL_MS = 500         # 명령 유효기간: 이보다 오래된 명령은 거부, 분사 중 갱신이 이만큼 끊기면 분사 정지
LINK_LOST_MS = 1000      # 판단부 신호가 이만큼 끊기면 모든 출력 끔
SPRAY_MAX_MS = 3000      # 명령 1개로 분사할 수 있는 최대 시간
EVENT_VOLUME_L = 5.0     # 사건 1건의 누적 분사량 한도
RESET_EVENT_IDLE_MS = 3000   # 분사가 끝나고 이 시간이 지나야 누적량을 0으로 되돌릴 수 있음
Q_MIN = 0.2              # 직분사 유량 목표 허용 범위 L/min (노즐 1개)
Q_MAX = 1.2
P_MAX_MPA = 0.6          # 이 압력을 넘으면 하드 고장(릴리프 밸브 0.5 MPa 가 못 막았다는 뜻)
HARD_TRIP_ON_LINK_LOST = False   # True: 판단부 두절 시 watchdog 펄스도 멈춰 K1 차단(최종 시연 설정)
SERVICE_MAX_MS = 3000    # 점검 모드에서 출력 하나를 켜 둘 수 있는 최대 시간

# ---------------- 펌프·유량 ----------------
PUMP_PWM_HZ = 1000
PUMP_B_DUTY_MIN = 0.35   # 펌프가 돌기 시작하는 최소 출력(실측해서 바꿈)
PUMP_B_KI = 0.5          # 유량 오차를 출력에 반영하는 세기
FLOW_K_A = 5880.0        # 유량 센서 A: 1 L 당 펄스 수 (YF-S401 표기값. 실측으로 보정)
FLOW_K_B = 5880.0
VALVE_LEAD_MS = 100      # 밸브를 먼저 열고 이 시간 뒤 펌프 기동
VALVE_LAG_MS = 100       # 펌프를 먼저 끄고 이 시간 뒤 밸브 닫음

# ---------------- 주기 ----------------
TEL_PERIOD_MS = 100      # 상태 보고 10 Hz
# 외부 watchdog TPS3430 은 '창(window)' 방식: 펄스가 너무 빨라도, 너무 늦어도 차단합니다.
# CWD 미연결 + SET0=1 + SET1=1 이면 창이 0.92~1.36초 → 1.1초마다 1번 보냅니다.
WDT_ENABLE = True
WDT_PERIOD_MS = 1100

# 아날로그 환산 (ADS1115 입력 → 실제 값)
DIV_PRESSURE = 1.5       # 압력 센서 출력을 10k/20k 로 2/3 배 했으므로 1.5 를 곱해 되돌림
DIV_VOLT = 5.7           # 47k/10k 분압 → (47+10)/10
PRESSURE_FULL_MPA = 1.2  # 센서 0.5 V = 0 MPa, 4.5 V = 1.2 MPa
