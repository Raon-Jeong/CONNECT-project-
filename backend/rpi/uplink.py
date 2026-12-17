"""관제 서버와 주고받기 (요구사항 FR-DB-001, 설계서 M2 '기록·관제').

판단부 → 서버 : 상태, 진압 이력, 알림, 시험 결과, 영상
서버 → 판단부 : 운전 명령(시작·정지·초기화·비상정지·설정)
통신이 끊긴 동안에는 보낼 것을 Raspberry Pi 의 SQLite 파일에 쌓아 두었다가, 다시 이어지면 올려 보냅니다.
"""
import json
import sqlite3
import threading
import time
from pathlib import Path

import requests


class Outbox:
    """보낼 것을 파일(SQLite)에 쌓아 두는 상자. 전원이 꺼져도 남습니다."""

    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, body TEXT, ts REAL)")
        self.db.commit()
        self.lock = threading.Lock()

    def put(self, kind: str, body: dict) -> None:
        with self.lock:
            self.db.execute("INSERT INTO outbox(kind, body, ts) VALUES(?,?,?)", (kind, json.dumps(body, ensure_ascii=False), time.time()))
            self.db.commit()

    def peek(self, limit: int = 50) -> list:
        with self.lock:
            return self.db.execute("SELECT id, kind, body FROM outbox ORDER BY id LIMIT ?", (limit,)).fetchall()

    def delete(self, ids: list) -> None:
        if ids:
            with self.lock:
                self.db.executemany("DELETE FROM outbox WHERE id=?", [(i,) for i in ids])
                self.db.commit()

    def count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]


class Uplink:
    """send(payload) -> 서버 응답 dict 를 넣어 주면 전송 방식(HTTP / 같은 프로그램 안)과 무관하게 동작합니다."""

    def __init__(self, send, outbox: Outbox, send_frame=None):
        self._send, self.outbox, self._send_frame = send, outbox, send_frame
        self.online = False
        self.commands: list = []
        self.status: dict = {}

    def push(self, kind: str, body: dict) -> None:
        """kind: event | alert | test | log"""
        body = dict(body)
        body.setdefault("ts", time.time())
        self.outbox.put(kind, body)

    def sync(self, status: dict) -> None:
        """상태를 올리고, 쌓인 것을 보내고, 명령을 받아 옵니다. 실패하면 다음에 다시 보냅니다."""
        rows = self.outbox.peek()
        payload = {"status": status, "items": [{"kind": k, "body": json.loads(b)} for _, k, b in rows],
                   "backlog": self.outbox.count()}
        try:
            r = self._send(payload)
            self.outbox.delete([i for i, _, _ in rows])
            self.commands.extend(r.get("commands", []))
            self.online = True
        except Exception:
            self.online = False

    def pull_commands(self) -> list:
        c, self.commands = self.commands, []
        return c

    def frame(self, kind: str, cam: str, data: bytes) -> None:
        if self.online and self._send_frame:
            try:
                self._send_frame(kind, cam, data)
            except Exception:
                pass


def http_sender(server_url: str, device_key: str = "flare-device"):
    s = requests.Session()
    s.headers["X-Device-Key"] = device_key
    base = server_url.rstrip("/")

    def send(payload: dict) -> dict:
        r = s.post(base + "/device/sync", json=payload, timeout=1.5)
        r.raise_for_status()
        return r.json()

    def send_frame(kind: str, cam: str, data: bytes) -> None:
        s.post(f"{base}/device/{kind}/{cam}", data=data, timeout=1.0)

    return send, send_frame
