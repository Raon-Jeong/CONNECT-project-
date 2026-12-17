"""판단부(장치)와 화면 사이의 중간 보관소.

판단부가 올린 최신 상태·영상을 들고 있고, 화면에서 누른 명령을 판단부가 가져갈 때까지 줄 세워 둡니다.
"""
import threading
import time

TABLE_OF = {"event": "events", "alert": "alerts", "test": "tests", "log": "state_log"}


class Hub:
    def __init__(self, db):
        self.db = db
        self.status: dict = {}
        self.frames: dict = {}        # ("frame"|"thermal", cam) -> (jpeg bytes, 받은 시각)
        self.commands: list = []
        self.last_seen = 0.0
        self.lock = threading.Lock()
        self._t_sensor = 0.0

    def sync(self, payload: dict) -> dict:
        """판단부가 0.2초마다 부릅니다: 상태·쌓인 기록을 받고, 대기 중인 명령을 돌려줍니다."""
        now = time.time()
        with self.lock:
            self.status = payload.get("status") or {}
            self.status["backlog"] = payload.get("backlog", 0)
            self.last_seen = now
            cmds, self.commands = self.commands, []
        for it in payload.get("items", []):
            table = TABLE_OF.get(it.get("kind"))
            if table:
                self.db.insert(table, it["body"])
        tel = self.status.get("tel") or {}
        if tel and now - self._t_sensor >= 5.0:
            self._t_sensor = now
            lv = tel.get("lvl", [1, 0])
            self.db.insert("sensor_log", {"ts": now, "qa": tel.get("qa"), "qb": tel.get("qb"), "vol": tel.get("vol"),
                                          "level_low": lv[0], "level_high": lv[1], "vbat": tel.get("vbat"),
                                          "vrail": tel.get("vrail"), "ac": tel.get("ac"), "k1": tel.get("k1")})
        return {"commands": cmds, "server_time": now}

    def put_frame(self, kind: str, cam: str, data: bytes) -> None:
        self.frames[(kind, cam)] = (data, time.time())

    def get_frame(self, kind: str, cam: str):
        return self.frames.get((kind, cam))

    def command(self, c: dict) -> None:
        with self.lock:
            self.commands.append(c)

    def device_online(self) -> bool:
        return time.time() - self.last_seen < 3.0
