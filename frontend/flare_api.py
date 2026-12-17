"""화면이 서버를 부르는 창구 (담당: 정승민). 화면 코드에서는 이 파일의 함수만 씁니다.

서버 주소는 환경변수 FLARE_SERVER 로 바꿉니다(기본 http://127.0.0.1:8000).
"""
import datetime as dt
import os

import requests
import streamlit as st

BASE = os.environ.get("FLARE_SERVER", "http://127.0.0.1:8000").rstrip("/")

STATE_COLOR = {"STOPPED": "gray", "IDLE": "green", "CANDIDATE": "orange", "CONFIRMED": "red", "AIM": "red",
               "SPRAY": "red", "REAIM": "red", "EXT_CHECK": "orange", "SPRINKLER": "blue", "RECHECK": "blue",
               "DONE": "green", "ESTOP": "violet", "CUTOFF": "violet"}
ALERT_ICON = {"CONFIRMED": ":material/local_fire_department:", "SUPPRESSED": ":material/check_circle:",
              "FAILED": ":material/warning:", "CUTOFF": ":material/block:", "INFER_SWITCH": ":material/swap_horiz:",
              "POWER": ":material/battery_alert:", "SMOKE": ":material/cloud:", "REJECTED": ":material/do_not_disturb_on:",
              "INFO": ":material/info:"}
ALERT_KO = {"CONFIRMED": "화점 확정", "SUPPRESSED": "진압 완료", "FAILED": "미진압", "CUTOFF": "차단",
            "INFER_SWITCH": "추론 위치 전환", "POWER": "전원", "SMOKE": "연기", "REJECTED": "후보 기각", "INFO": "안내"}


class ApiError(Exception):
    pass


def _headers() -> dict:
    return {"Authorization": "Bearer " + st.session_state.get("token", "")}


def _call(method: str, path: str, **kw):
    try:
        r = requests.request(method, BASE + path, headers=_headers(), timeout=4, **kw)
    except requests.RequestException:
        raise ApiError(f"서버({BASE})에 연결할 수 없습니다. 서버가 켜져 있는지 확인하세요.")
    if r.status_code == 401 and path != "/api/login":
        st.session_state.pop("token", None)
        raise ApiError("로그인이 만료되었습니다. 다시 로그인하세요.")
    if r.status_code >= 400:
        try:
            msg = r.json().get("detail", r.text)
        except ValueError:
            msg = r.text
        raise ApiError(str(msg))
    return r


def get(path: str, **params):
    return _call("GET", path, params=params).json()


def post(path: str, body: dict | None = None):
    return _call("POST", path, json=body or {}).json()


def put(path: str, body: dict):
    return _call("PUT", path, json=body).json()


def patch(path: str, body: dict):
    return _call("PATCH", path, json=body).json()


def delete(path: str):
    return _call("DELETE", path).json()


def image(kind: str, cam: str):
    """kind: frame(검출 결과가 그려진 CCTV 영상) | thermal(열화상). (바이트, 몇 초 전 영상인지) 또는 (None, None)"""
    try:
        r = _call("GET", f"/api/{kind}/{cam}")
        return r.content, float(r.headers.get("X-Age", 0))
    except ApiError:
        return None, None


def login(username: str, password: str) -> None:
    r = _call("POST", "/api/login", json={"username": username, "password": password}).json()
    st.session_state["token"] = r["token"]
    st.session_state["username"] = r["username"]


def when(ts) -> str:
    return "-" if not ts else dt.datetime.fromtimestamp(float(ts)).strftime("%m-%d %H:%M:%S")


def show_error(e: Exception) -> None:
    st.error(str(e))
