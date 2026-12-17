"""관제 서버 API (요구사항 FR-AD-001~004, FR-SF-001, FR-DB-001~004).

화면(frontend)은 여기 있는 주소만 부릅니다. 주소·응답 모양을 바꾸면 화면 담당(정승민)에게 먼저 알립니다.
실행 후 http://127.0.0.1:8000/docs 에서 모든 주소를 눌러 볼 수 있습니다.
"""
import secrets
import time

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel

from common.config import DATA_DIR
from common.schemas import RESULT_KO
from vision import calib as vcalib
from vision.aiming import flow_to_speed, straight_range
from vision.coverage import cover_radius, units_needed

from .db import DB, check_pw, hash_pw
from .hub import Hub

CONTROL_ACTIONS = ("start", "stop", "reset", "estop", "estop_release")
TARGETS = {"recall": 0.80, "precision": 0.80, "reach_rate": 0.80, "false_alarm_rate": 0.05,
           "spray_delay_s": 5.0, "fps": 10.0, "edge_switch_s": 3.0, "backup_min": 30, "estop_s": 1.0}


class Login(BaseModel):
    username: str
    password: str


class PwChange(BaseModel):
    old: str
    new: str


class Values(BaseModel):
    values: dict


class Shot(BaseModel):
    pan: float
    tilt: float
    q: float = 0.0
    land_x: float
    land_y: float


class TestRun(BaseModel):
    mode: str = "feedback"       # feedback | fixed
    x: float
    y: float
    nozzle: str | None = None
    note: str = ""


class TestPatch(BaseModel):
    reached: int | None = None
    false_alarm: int | None = None
    false_spray: int | None = None
    note: str | None = None


def create_app(cfg: dict, db_path=None, sim=None, device_key: str = "flare-device") -> FastAPI:
    app = FastAPI(title="FS-C 관제 서버", version="1.0")
    db = DB(db_path or DATA_DIR / "flare.db")
    hub = Hub(db)
    tokens: dict = {}
    app.state.db, app.state.hub, app.state.cfg, app.state.sim = db, hub, cfg, sim

    def auth(authorization: str | None = Header(None)) -> str:
        tok = (authorization or "").removeprefix("Bearer ").strip()
        if tok not in tokens:
            raise HTTPException(401, "로그인이 필요합니다.")
        return tokens[tok]

    # ------------------------------------------------------------ 공통
    @app.get("/health")
    def health():
        return {"ok": True, "device_online": hub.device_online(), "demo": sim is not None}

    @app.post("/api/login")
    def login(b: Login):
        u = db.q("SELECT * FROM users WHERE username=?", (b.username,))
        if not u or not check_pw(b.password, u[0]["pw_hash"]):
            db.audit(b.username, "login_fail")
            raise HTTPException(401, "아이디 또는 비밀번호가 다릅니다.")
        tok = secrets.token_hex(16)
        tokens[tok] = b.username
        db.audit(b.username, "login")
        return {"token": tok, "username": b.username}

    @app.post("/api/password")
    def password(b: PwChange, user: str = Depends(auth)):
        u = db.q("SELECT * FROM users WHERE username=?", (user,))[0]
        if not check_pw(b.old, u["pw_hash"]):
            raise HTTPException(400, "현재 비밀번호가 다릅니다.")
        if len(b.new) < 8:
            raise HTTPException(400, "새 비밀번호는 8자 이상이어야 합니다.")
        db.x("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(b.new), u["id"]))
        db.audit(user, "password_change")
        return {"ok": True}

    # ------------------------------------------------------------ 실시간 관제 (FR-AD-001)
    @app.get("/api/status")
    def status(user: str = Depends(auth)):
        age = {f"{k}_{c}": round(time.time() - t, 1) for (k, c), (_, t) in hub.frames.items()}
        return {"device_online": hub.device_online(), "last_seen": hub.last_seen, "demo": sim is not None,
                "frame_age": age, "status": hub.status}

    @app.get("/api/frame/{cam}")
    def frame(cam: str, user: str = Depends(auth)):
        f = hub.get_frame("frame", cam)
        if not f:
            raise HTTPException(404, "아직 받은 영상이 없습니다.")
        return Response(f[0], media_type="image/jpeg", headers={"X-Age": f"{time.time() - f[1]:.1f}"})

    @app.get("/api/thermal/{cam}")
    def thermal(cam: str, user: str = Depends(auth)):
        f = hub.get_frame("thermal", cam)
        if not f:
            raise HTTPException(404, "아직 받은 열화상이 없습니다.")
        return Response(f[0], media_type="image/jpeg", headers={"X-Age": f"{time.time() - f[1]:.1f}"})

    # ------------------------------------------------------------ 운전 명령·비상정지 (FR-AD-002, FR-SF-001/004)
    @app.post("/api/control/{action}")
    def control(action: str, user: str = Depends(auth)):
        if action not in CONTROL_ACTIONS:
            raise HTTPException(400, f"쓸 수 있는 명령: {', '.join(CONTROL_ACTIONS)}")
        hub.command({"action": action})
        db.audit(user, "control:" + action)
        return {"ok": True, "action": action, "device_online": hub.device_online()}

    # ------------------------------------------------------------ 알림 (FR-AD-004)
    @app.get("/api/alerts")
    def alerts(since_id: int = 0, limit: int = 50, user: str = Depends(auth)):
        return db.q("SELECT * FROM alerts WHERE id>? ORDER BY id DESC LIMIT ?", (since_id, limit))

    @app.post("/api/alerts/{aid}/ack")
    def ack(aid: int, user: str = Depends(auth)):
        db.x("UPDATE alerts SET ack=1 WHERE id=?", (aid,))
        return {"ok": True}

    # ------------------------------------------------------------ 진압 이력 (FR-DB-001/002)
    @app.get("/api/events")
    def events(t_from: float = 0, t_to: float = 0, result: str = "", limit: int = 200, user: str = Depends(auth)):
        sql, args = "SELECT * FROM events WHERE 1=1", []
        if t_from:
            sql += " AND confirmed_at>=?"
            args.append(t_from)
        if t_to:
            sql += " AND confirmed_at<=?"
            args.append(t_to)
        if result:
            sql += " AND result=?"
            args.append(result)
        rows = db.q(sql + " ORDER BY id DESC LIMIT ?", args + [limit])
        for r in rows:
            r["result_ko"] = RESULT_KO.get(r["result"], r["result"])
        return rows

    @app.get("/api/events/{eid}")
    def event(eid: int, user: str = Depends(auth)):
        r = db.q("SELECT * FROM events WHERE id=?", (eid,))
        if not r:
            raise HTTPException(404, "그 번호의 이력이 없습니다.")
        r[0]["result_ko"] = RESULT_KO.get(r[0]["result"], r[0]["result"])
        return r[0]

    @app.get("/api/metrics")
    def metrics(user: str = Depends(auth)):
        """성능 지표 (FR-DB-003): 조준 방식별 도달률·오차·소요시간, 진압 성공률, 분사 시작 지연."""
        out = {"targets": TARGETS, "aim": {}, "events": {}}
        for mode in ("fixed", "feedback"):
            rows = db.q("SELECT * FROM tests WHERE aim_mode=?", (mode,))
            errs = [r["error_m"] for r in rows if r["error_m"] is not None]
            hit_t = [r["elapsed_s"] for r in rows if r["reached"]]
            out["aim"][mode] = {"n": len(rows), "reach_rate": round(sum(r["reached"] or 0 for r in rows) / len(rows), 3) if rows else None,
                                "mean_error_m": round(sum(errs) / len(errs), 3) if errs else None,
                                "mean_elapsed_s": round(sum(hit_t) / len(hit_t), 2) if hit_t else None}
        ev = db.q("SELECT * FROM events WHERE result!='ABORT'")
        delays = [e["spray_delay_s"] for e in ev if e["spray_delay_s"] is not None]
        out["events"] = {"n": len(ev), "success": sum(e["result"] == "SUCCESS" for e in ev),
                         "success_rate": round(sum(e["result"] == "SUCCESS" for e in ev) / len(ev), 3) if ev else None,
                         "mean_spray_delay_s": round(sum(delays) / len(delays), 2) if delays else None,
                         "max_spray_delay_s": round(max(delays), 2) if delays else None}
        t = db.q("SELECT COUNT(*) n, SUM(false_alarm) fa, SUM(false_spray) fs FROM tests")[0]
        out["false"] = {"tests": t["n"], "false_alarm": t["fa"] or 0, "false_spray": t["fs"] or 0}
        return out

    # ------------------------------------------------------------ 설정 (FR-AD-003, FR-DB-004)
    @app.get("/api/settings")
    def get_settings(user: str = Depends(auth)):
        saved = db.get_setting("decision", {})
        live = (hub.status or {}).get("settings") or {}
        return {"values": {**cfg["decision"], **saved, **live}, "saved": saved, "device_online": hub.device_online()}

    @app.put("/api/settings")
    def put_settings(b: Values, user: str = Depends(auth)):
        bad = [k for k in b.values if k not in cfg["decision"]]
        if bad:
            raise HTTPException(400, f"없는 설정 이름: {bad}")
        saved = {**db.get_setting("decision", {}), **b.values}
        db.set_setting("decision", saved, user)
        hub.command({"action": "settings", "values": b.values})
        db.audit(user, "settings", b.values)
        return {"ok": True, "saved": saved}

    # ------------------------------------------------------------ 좌표 맞춤·점검 (FR-CT-009/010)
    def shots_path(nozzle: str):
        if nozzle not in cfg["nozzles"]:
            raise HTTPException(404, f"없는 노즐: {nozzle}")
        return DATA_DIR / "calib" / f"shots_{nozzle}.csv"

    @app.get("/api/calib/{nozzle}")
    def calib_get(nozzle: str, user: str = Depends(auth)):
        rows = vcalib.load_rows(shots_path(nozzle))
        fit = None
        if len(rows) >= 6:
            m = vcalib.fit_calib(rows)
            fit = {"n": m.n, "rmse_deg": round(m.rmse_deg, 3)}
        return {"nozzle": nozzle, "rows": rows, "fit": fit, "need": 27}

    @app.post("/api/calib/{nozzle}/shot")
    def calib_shot(nozzle: str, b: Shot, user: str = Depends(auth)):
        vcalib.append_row(shots_path(nozzle), b.pan, b.tilt, b.q, b.land_x, b.land_y)
        db.insert("calib_shots", {"ts": time.time(), "nozzle": nozzle, **b.model_dump()})
        db.audit(user, "calib_shot", {"nozzle": nozzle, **b.model_dump()})
        return calib_get(nozzle, user)

    @app.delete("/api/calib/{nozzle}")
    def calib_clear(nozzle: str, user: str = Depends(auth)):
        p = shots_path(nozzle)
        if p.exists():
            p.rename(p.with_suffix(f".{int(time.time())}.bak"))
        db.audit(user, "calib_clear", nozzle)
        return {"ok": True}

    @app.post("/api/calib/dry")
    def calib_dry(b: Values, user: str = Depends(auth)):
        hub.command({"action": "dry", "on": bool(b.values.get("on"))})
        db.audit(user, "dry", b.values)
        return {"ok": True}

    @app.get("/api/coverage")
    def coverage(height: float = 2.4, flow: float = 0.94, orifice: float = 1.0, tilt: float = 55.0,
                 drop: float = 0.15, room_w: float = 0.0, room_d: float = 0.0, user: str = Depends(auth)):
        v = flow_to_speed(flow, orifice)
        L = straight_range(v, drop)
        r = cover_radius(height, L, tilt)
        return {"speed_mps": round(v, 2), "range_m": round(L, 2), "radius_m": round(r, 2),
                "units": units_needed(room_w, room_d, r) if room_w and room_d else None}

    # ------------------------------------------------------------ 조준 방식 비교 시험 (FR-CT-011, FR-DB-003)
    @app.post("/api/tests/run")
    def tests_run(b: TestRun, user: str = Depends(auth)):
        if b.mode not in ("feedback", "fixed"):
            raise HTTPException(400, "mode 는 feedback 또는 fixed")
        if (hub.status or {}).get("state") != "IDLE":
            raise HTTPException(409, "장치가 '대기(감시)' 상태일 때만 시험할 수 있습니다.")
        hub.command({"action": "test", **b.model_dump()})
        db.audit(user, "test_run", b.model_dump())
        return {"ok": True}

    @app.get("/api/tests")
    def tests(limit: int = 300, user: str = Depends(auth)):
        return db.q("SELECT * FROM tests ORDER BY id DESC LIMIT ?", (limit,))

    @app.patch("/api/tests/{tid}")
    def tests_patch(tid: int, b: TestPatch, user: str = Depends(auth)):
        v = {k: x for k, x in b.model_dump().items() if x is not None}
        if v:
            db.x(f"UPDATE tests SET {','.join(k + '=?' for k in v)} WHERE id=?", list(v.values()) + [tid])
            db.audit(user, "test_patch", {"id": tid, **v})
        return {"ok": True}

    @app.get("/api/logs")
    def logs(kind: str = "", limit: int = 100, user: str = Depends(auth)):
        if kind:
            return db.q("SELECT * FROM state_log WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, limit))
        return db.q("SELECT * FROM state_log ORDER BY id DESC LIMIT ?", (limit,))

    @app.get("/api/audit")
    def audit(limit: int = 100, user: str = Depends(auth)):
        return db.q("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))

    @app.get("/api/sensors")
    def sensors(limit: int = 240, user: str = Depends(auth)):
        return db.q("SELECT * FROM sensor_log ORDER BY id DESC LIMIT ?", (limit,))[::-1]

    # ------------------------------------------------------------ 판단부(장치)가 부르는 주소
    def device(x_device_key: str | None = Header(None)):
        if x_device_key != device_key:
            raise HTTPException(401, "장치 키가 다릅니다.")

    @app.post("/device/sync", dependencies=[Depends(device)])
    def device_sync(payload: dict):
        return hub.sync(payload)

    @app.post("/device/{kind}/{cam}", dependencies=[Depends(device)])
    async def device_frame(kind: str, cam: str, request: Request):
        if kind not in ("frame", "thermal"):
            raise HTTPException(404)
        hub.put_frame(kind, cam, await request.body())
        return {"ok": True}

    # ------------------------------------------------------------ 가상 시험 조작 (데모 실행 때만)
    if sim is not None:
        @app.post("/sim/fire")
        def sim_fire(b: Values, user: str = Depends(auth)):
            v = b.values
            sim.add_fire(float(v.get("x", 0.9)), float(v.get("y", 0.6)), v.get("kind", "real"))
            return {"ok": True}

        @app.post("/sim/clear")
        def sim_clear(user: str = Depends(auth)):
            sim.clear_fires()
            return {"ok": True}

        @app.post("/sim/set")
        def sim_set(b: Values, user: str = Depends(auth)):
            sim.set(**b.values)
            return {"ok": True, "state": sim.state()}

        @app.get("/sim/state")
        def sim_state(user: str = Depends(auth)):
            return sim.state()

    return app
