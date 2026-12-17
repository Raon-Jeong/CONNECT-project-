"""영상·열화상 입력 (요구사항 FR-AI-001).

- RtspCamera     : 기존 CCTV / IP 카메라(RTSP) 또는 영상 파일. 최신 프레임만 보관
- ThermalReceiver: 열화상 전송 보드(Pico 2 W)가 UDP 로 보내는 온도 행렬 수신
"""
import socket
import struct
import threading
import time

import cv2
import numpy as np


class RtspCamera:
    """src: "rtsp://사용자:비밀번호@192.168.0.21:554/stream2" 또는 영상 파일 경로 또는 웹캠 번호(0)"""

    def __init__(self, name: str, src, width: int, height: int):
        self.name, self.src, self.size = name, src, (width, height)
        self.frame = None
        self.t_frame = 0.0
        self._run = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while self._run:
            cap = cv2.VideoCapture(self.src)
            if not cap.isOpened():
                time.sleep(2.0)                      # 연결 실패 → 2초 뒤 다시
                continue
            is_file = isinstance(self.src, str) and not self.src.startswith(("rtsp://", "http://"))
            while self._run:
                ok, f = cap.read()
                if not ok:
                    if is_file:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)   # 파일은 처음부터 다시
                        continue
                    break
                self.frame = cv2.resize(f, self.size, interpolation=cv2.INTER_AREA)
                self.t_frame = time.time()
                if is_file:
                    time.sleep(1 / 15)
            cap.release()

    def read(self):
        return self.frame

    def age(self) -> float:
        return time.time() - self.t_frame if self.t_frame else 1e9

    def close(self) -> None:
        self._run = False


class ThermalReceiver:
    """UDP 포트 하나 = 카메라 1조의 열화상. 조각 2개를 모아 24×32 온도 행렬(도)을 만듭니다."""

    def __init__(self, port: int):
        self.port = port
        self.temps = None
        self.t_frame = 0.0
        self._parts = {}
        self._seq = None
        self._run = True
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", port))
        self.sock.settimeout(0.5)
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while self._run:
            try:
                data, _ = self.sock.recvfrom(2048)
            except (socket.timeout, OSError):
                continue
            self.feed(data)

    def feed(self, data: bytes) -> None:
        if len(data) != 7 + 768 or data[:2] != b"FT":
            return
        _, cam, seq, part, nparts = struct.unpack_from("<2sBHBB", data, 0)
        if seq != self._seq:
            self._seq, self._parts = seq, {}
        self._parts[part] = np.frombuffer(data, dtype="<i2", count=384, offset=7).astype(np.float32) / 100.0
        if len(self._parts) == nparts:
            self.temps = np.concatenate([self._parts[i] for i in range(nparts)]).reshape(24, 32)
            self.t_frame = time.time()

    def read(self, max_age: float = 1.5):
        """최근 max_age 초 안에 받은 프레임만 돌려줍니다(오래되면 None = 열화상 없음)."""
        return self.temps if (time.time() - self.t_frame) <= max_age else None

    def close(self) -> None:
        self._run = False
        self.sock.close()


def pack_thermal(cam_id: int, seq: int, temps: np.ndarray) -> list[bytes]:
    """온도 행렬을 전송 보드와 같은 형식의 UDP 조각 2개로 만듭니다(시험·가상 전송용)."""
    flat = np.clip(np.asarray(temps, np.float32).reshape(-1) * 100.0, -32000, 32000).astype("<i2")
    return [struct.pack("<2sBHBB", b"FT", cam_id, seq & 0xFFFF, part, 2) + flat[part * 384:(part + 1) * 384].tobytes()
            for part in (0, 1)]
