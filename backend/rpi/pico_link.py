"""Pico 2 와의 USB 직렬 통신 (요구사항 FR-CT-001).

판단부는 '내용'만 만들고, 이 계층이 세션 번호·순번·시각(pt)을 붙여 보냅니다.
가상 시험의 sim.fake_pico.SimPicoLink 와 사용법이 같습니다(start, submit, tick, poll_replies, tel).
"""
import threading
import time

from common import protocol


def find_port() -> str | None:
    """Raspberry Pi Pico(USB 제조사 번호 0x2E8A)가 꽂힌 포트 이름을 찾습니다."""
    from serial.tools import list_ports

    ports = list(list_ports.comports())
    for p in ports:
        if p.vid == 0x2E8A:
            return p.device
    return None


def list_ports_text() -> list[str]:
    from serial.tools import list_ports

    return [f"{p.device}  {p.description}  VID={p.vid and hex(p.vid)}" for p in list_ports.comports()]


class PicoLink:
    is_sim = False

    def __init__(self, port: str | None = None, baud: int = protocol.BAUD):
        self.port = port or find_port()
        self.baud = baud
        self.ser = None
        self.tel: dict = {}
        self.tel_time = 0.0
        self.sid = 0
        self.seq = 0
        self.hello_info: dict = {}
        self.boot_info: dict = {}
        self._replies: list = []
        self._lock = threading.Lock()
        self._run = False
        self.on_line = None            # 받은 줄을 그대로 보고 싶을 때(점검 도구)

    def start(self, timeout: float = 4.0) -> dict:
        import serial

        if not self.port:
            raise RuntimeError("Pico 를 찾지 못했습니다. USB 케이블(데이터용)과 포트를 확인하세요.")
        self.ser = serial.Serial(self.port, self.baud, timeout=0.05)
        self._run = True
        threading.Thread(target=self._reader, daemon=True).start()
        t0 = time.time()
        while time.time() - t0 < timeout:
            self.hello_info = {}
            self.ser.write(protocol.encode({"t": "hello"}))
            t1 = time.time()
            while time.time() - t1 < 0.6:
                if self.hello_info:
                    self.sid, self.seq = self.hello_info["sid"], 0
                    return self.hello_info
                time.sleep(0.02)
        raise RuntimeError("Pico 가 hello 에 답하지 않습니다. 펌웨어(main.py)가 들어 있는지, Thonny 가 포트를 잡고 있지 않은지 확인하세요.")

    def _reader(self) -> None:
        buf = b""
        while self._run:
            try:
                data = self.ser.read(256)
            except Exception:
                self._run = False
                break
            if not data:
                continue
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if self.on_line:
                    self.on_line(line.decode("utf-8", "ignore").strip())
                m = protocol.decode(line)
                if not m:
                    continue
                t = m["t"]
                if t == "tel":
                    self.tel, self.tel_time = m, time.time()
                elif t == "hello":
                    self.hello_info = m
                elif t == "boot":
                    self.boot_info = m
                else:
                    with self._lock:
                        self._replies.append(m)

    def submit(self, msg: dict) -> list:
        m = dict(msg)
        with self._lock:
            m["sid"] = self.sid
            self.seq += 1
            m["seq"] = self.seq
            if m["t"] == "cmd" and "pt" not in m:
                m["pt"] = self.tel.get("ms", 0)
            self.ser.write(protocol.encode(m))
        return []

    def send_raw(self, m: dict) -> list:
        with self._lock:
            self.ser.write(protocol.encode(m))
        return []

    def tick(self) -> None:
        pass

    def poll_replies(self) -> list:
        with self._lock:
            r, self._replies = self._replies, []
        return r

    def request(self, msg: dict, timeout: float = 0.6) -> dict | None:
        """보내고 그 순번의 응답(ack/nak)을 기다립니다. 점검 도구용."""
        self.submit(msg)
        seq = self.seq
        t0 = time.time()
        keep = []
        while time.time() - t0 < timeout:
            for r in self.poll_replies():
                if r.get("seq") == seq:
                    with self._lock:
                        self._replies = keep + self._replies
                    return r
                keep.append(r)
            time.sleep(0.01)
        return None

    def close(self) -> None:
        self._run = False
        time.sleep(0.1)
        if self.ser:
            self.ser.close()


class MirrorLink:
    """건식 통합 시험용: 판단부가 보내는 명령을 '주 링크'(가상 Pico)와 '실물 Pico' 양쪽에 보냅니다.

    - 판단에는 주 링크의 응답·상태 보고만 씁니다(가상 세계의 물이 가상 불을 끔).
    - 실물 Pico 는 같은 명령을 받아 서보를 실제로 돌립니다. 건식 모드(dry)로 두므로 밸브·펌프는 움직이지 않습니다.
    - 실물이 명령을 거부하면 사유를 화면에 찍습니다(판단에는 영향 없음).
    """

    is_sim = True

    def __init__(self, primary, real, dry: bool = True):
        self.primary, self.real, self.dry = primary, real, dry
        self.real_naks = 0
        self.real_sent = 0

    @property
    def tel(self) -> dict:
        return self.primary.tel

    def start(self) -> dict:
        info = self.primary.start()
        r = self.real.start()
        print("[정보] 실물 Pico(미러) 연결:", r)
        if self.dry:
            self.real.submit({"t": "dry", "on": 1})
        return info

    def submit(self, msg: dict) -> list:
        try:
            self.real.submit(msg)
            self.real_sent += 1
        except Exception as e:                 # 실물이 빠져도 가상 쪽 시험은 계속
            print("[주의] 실물 Pico 로 보내지 못했습니다:", e)
        return self.primary.submit(msg)

    def send_raw(self, m: dict) -> list:
        return self.primary.send_raw(m)

    def tick(self) -> None:
        self.primary.tick()
        self.real.tick()
        for r in self.real.poll_replies():
            if r.get("t") == "nak":
                self.real_naks += 1
                print(f"[실물 Pico 거부] 순번 {r.get('seq')}: {r.get('why')} — {protocol.NAK_WHY.get(r.get('why'), '')}")

    def poll_replies(self) -> list:
        return self.primary.poll_replies()

    def close(self) -> None:
        self.primary.close()
        self.real.close()

