"""SQLite 저장소 (요구사항 FR-DB-001~004). 테이블명세서는 아래 SCHEMA 와 같아야 합니다."""
import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'admin', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events(                 -- 진압 이력 (FR-DB-001)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at REAL, confirmed_at REAL, spray_started_at REAL, ended_at REAL, spray_delay_s REAL,
  fire_x REAL, fire_y REAL, cams TEXT, nozzles TEXT, max_c REAL,
  spray_sec REAL, volume_l REAL, reaim_count INTEGER, error_m REAL,
  result TEXT, aim_mode TEXT, infer_mode TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS alerts(                 -- 알림 (FR-AD-004)
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL,
  ack INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tests(                  -- 시험 결과 (FR-DB-003)
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, aim_mode TEXT, nozzle TEXT,
  target_x REAL, target_y REAL, dist REAL, reached INTEGER, error_m REAL, elapsed_s REAL,
  reaim_count INTEGER, false_alarm INTEGER NOT NULL DEFAULT 0, false_spray INTEGER NOT NULL DEFAULT 0, note TEXT);
CREATE TABLE IF NOT EXISTS settings(               -- 설정 값 (FR-DB-004)
  key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL, updated_by TEXT);
CREATE TABLE IF NOT EXISTS calib_shots(            -- 좌표 맞춤 기록 (FR-CT-009)
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, nozzle TEXT NOT NULL,
  pan REAL, tilt REAL, q REAL, land_x REAL, land_y REAL);
CREATE TABLE IF NOT EXISTS audit_log(              -- 운전 명령·설정 변경 기록 (NFR-DE-003)
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, username TEXT, action TEXT NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS state_log(              -- 전원·통신·추론 위치 전환 이력
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS sensor_log(             -- 센서 기록(5초 간격)
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, qa REAL, qb REAL, vol REAL,
  level_low INTEGER, level_high INTEGER, vbat REAL, vrail REAL, ac INTEGER, k1 INTEGER);
"""

DEFAULT_USER = ("admin", "flare1234")


def hash_pw(pw: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    return salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 100_000).hex()


def check_pw(pw: str, stored: str) -> bool:
    salt, _ = stored.split("$", 1)
    return hash_pw(pw, bytes.fromhex(salt)) == stored


class DB:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.con.executescript(SCHEMA)
            self.con.commit()
        self.cols = {t: [r["name"] for r in self.q(f"PRAGMA table_info({t})")]
                     for t in ("events", "alerts", "tests", "calib_shots", "state_log", "sensor_log", "audit_log")}
        if not self.q("SELECT id FROM users LIMIT 1"):
            self.x("INSERT INTO users(username, pw_hash, role, created_at) VALUES(?,?,?,?)",
                   (DEFAULT_USER[0], hash_pw(DEFAULT_USER[1]), "admin", time.time()))

    def q(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def x(self, sql: str, args=()) -> int:
        with self.lock:
            cur = self.con.execute(sql, args)
            self.con.commit()
            return cur.lastrowid

    def insert(self, table: str, row: dict) -> int:
        """row 에서 그 테이블에 있는 열만 골라 넣습니다(모르는 키는 버림)."""
        keys = [k for k in row if k in self.cols[table] and k != "id"]
        sql = f"INSERT INTO {table}({','.join(keys)}) VALUES({','.join('?' * len(keys))})"
        return self.x(sql, [row[k] for k in keys])

    def audit(self, username: str, action: str, detail="") -> None:
        self.insert("audit_log", {"ts": time.time(), "username": username, "action": action,
                                  "detail": detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)})

    def get_setting(self, key: str, default=None):
        r = self.q("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(r[0]["value"]) if r else default

    def set_setting(self, key: str, value, user: str = "") -> None:
        self.x("INSERT INTO settings(key, value, updated_at, updated_by) VALUES(?,?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
               (key, json.dumps(value, ensure_ascii=False), time.time(), user))
