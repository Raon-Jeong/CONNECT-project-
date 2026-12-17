"""Raspberry Pi(판단부) <-> Pico 2(구동 제한부) 통신 약속.

USB 직렬(115200 bps), 한 줄에 JSON 한 개. 줄 끝은 '\\n'.

판단부 -> Pico
  {"t":"hello"}                                   세션 시작. Pico 가 새 세션 번호(sid)를 줍니다.
  {"t":"ping","sid":S,"seq":N}                    "나 살아 있음". 0.1~0.2초마다 보냅니다.
  {"t":"cmd","sid":S,"seq":N,"pt":T,"nz":1,"pan":10.0,"tilt":30.0,
   "jet":1,"spr":1,"q":0.8,"dur":3000}            조준·분사 명령
        pt  = 판단부가 마지막으로 받은 Pico 시각(ms). 0.5초보다 오래되면 Pico 가 거부(EXPIRED)
        jet = 직분사 밸브, spr = 스프링클러 밸브 (1 열림 / 0 닫힘)
        q   = 직분사 유량 목표 L/min,  dur = 이 명령으로 분사할 시간 ms (최대 3000)
  {"t":"stop","sid":S,"seq":N}                    분사 전부 정지(서보는 유지)
  {"t":"home","sid":S,"seq":N}                    노즐을 기준 각도로, 서보 힘 풀기
  {"t":"reset_event","sid":S,"seq":N}             새 사건 시작 — 누적 분사량 0으로
  {"t":"dry","sid":S,"seq":N,"on":1}              건식 모드(물 없이 서보만)
  {"t":"service","sid":S,"seq":N,"on":1}          점검 모드(부품 하나씩 켜 보기)
  {"t":"raw","sid":S,"seq":N,"out":"vs1","on":1,"ms":500}   점검 모드에서만: 출력 하나를 잠깐 켬
  {"t":"trip","sid":S,"seq":N}                    점검 모드에서만: 일부러 하드 고장(watchdog 펄스 정지 시험)
  {"t":"clear","sid":S,"seq":N}                   소프트 고장 해제

Pico -> 판단부
  {"t":"boot","fw":"1.0.0","i2c":["0x40","0x48"]} 전원이 들어온 직후 1회
  {"t":"hello","sid":S,"fw":..,"limits":{..}}     hello 응답
  {"t":"ack","seq":N}                             명령 수락
  {"t":"nak","seq":N,"why":"ANGLE"}               명령 거부 + 사유
  {"t":"tel", ...}                                0.1초마다 상태 보고 (아래 TEL_KEYS)
"""
import json

BAUD = 115200

NAK_WHY = {
    "FAULT": "고장 상태라 받지 않음",
    "SESSION": "세션 번호가 다름",
    "SEQ": "순번이 증가하지 않음(같거나 예전 명령)",
    "EXPIRED": "유효기간 0.5초가 지난 명령",
    "NOZZLE": "없는 노즐 번호",
    "ANGLE": "허용 각도 밖",
    "FLOW": "허용 유량 밖",
    "DURATION": "명령당 분사 3초 초과",
    "VOLUME": "사건 누적 분사량 한도 초과",
    "LOW_LEVEL": "저수위 — 펌프 금지",
    "RAIL_OFF": "구동 전원이 꺼져 있음(비상정지·차단)",
    "FORMAT": "형식 오류",
    "MODE": "지금 모드에서는 쓸 수 없는 명령",
    "BUSY": "분사 중이라 할 수 없음",
}

TEL_KEYS = {
    "ms": "Pico 시각(ms)", "sid": "세션", "seq": "마지막으로 받은 순번",
    "flt": "소프트 고장 이름(없으면 빈 문자열)", "hard": "하드 고장 이름", "warn": "경고",
    "dry": "건식 모드", "ang": "[N1 팬, N1 틸트, N2 팬, N2 틸트] 현재 각도(도)",
    "vj": "직분사 밸브 [N1, N2]", "vs": "스프링클러 밸브 [N1, N2]",
    "pa": "펌프 A 켜짐", "pb": "펌프 B 출력(0~100 %)",
    "qa": "유량 A L/min", "qb": "유량 B L/min", "vol": "사건 누적 분사량 L",
    "pra": "압력 A MPa", "prb": "압력 B MPa",
    "lvl": "[하한 정상(1=물 있음), 상한 도달]", "k1": "접촉기 K1 투입(1=구동 전원 있음)",
    "ac": "상용 전원(1=있음)", "vbat": "배터리 전압 V", "vrail": "구동 레일 전압 V",
}


def encode(msg: dict) -> bytes:
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


def decode(line) -> dict | None:
    """한 줄을 dict 로. JSON 이 아니면 None (Pico 가 찍는 일반 글자는 무시)."""
    if isinstance(line, (bytes, bytearray)):
        line = line.decode("utf-8", "ignore")
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) and "t" in d else None


def make_cmd(nz: int, pan: float, tilt: float, jet: int = 0, spr: int = 0, q: float = 0.0, dur: int = 0) -> dict:
    """세션·순번·시각은 통신 계층(PicoLink)이 붙입니다. 판단부는 내용만 만듭니다."""
    return {"t": "cmd", "nz": int(nz), "pan": round(float(pan), 2), "tilt": round(float(tilt), 2),
            "jet": int(bool(jet)), "spr": int(bool(spr)), "q": round(float(q), 3), "dur": int(dur)}
