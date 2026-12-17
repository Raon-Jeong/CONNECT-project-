"""FS-C 관제 Web (Streamlit). 실행:  streamlit run frontend/app.py

메뉴 (기획서 그림 7)
  실시간 감지 화면 — CCTV·열화상·검출 결과          (FR-AD-001)
  운전 제어        — 비상정지, 운전 시작·정지·초기화  (FR-AD-002, FR-SF-001/004)
  진압 이력·알림   — 이력 조회, 그래프                (FR-DB-002, FR-AD-004)
  조준 방식 시험   — 고정 ↔ 피드백 비교               (FR-CT-011, FR-DB-003)
  설정·좌표 맞춤   — 판단 기준, 좌표 맞춤, 점검        (FR-AD-003)
비상정지 버튼은 어느 화면에서든 왼쪽 옆줄에 항상 보입니다(NFR-DV-003).
"""
import os

import streamlit as st

import flare_api as api

st.set_page_config(page_title="FS-C 관제", page_icon=":material/local_fire_department:", layout="wide")


def login_view() -> None:
    st.title("FS-C 화재 초동 진압 장치 관제")
    st.caption(f"서버: {api.BASE}")
    with st.form("login"):
        u = st.text_input("아이디", value="admin")
        p = st.text_input("비밀번호", type="password")
        if st.form_submit_button("로그인", type="primary"):
            try:
                api.login(u, p)
                st.rerun()
            except api.ApiError as e:
                api.show_error(e)
    st.info("처음 비밀번호는 flare1234 입니다. 로그인 후 '설정' 화면에서 바꾸세요.")


@st.fragment(run_every=1.0)
def side_status() -> None:
    """옆줄: 장치 상태와 비상정지 버튼(1초마다 새로 고침)."""
    try:
        s = api.get("/api/status")
    except api.ApiError as e:
        st.error(str(e))
        return
    d = s.get("status") or {}
    state = d.get("state", "STOPPED")
    if not s["device_online"]:
        st.error("장치 연결 끊김")
    st.markdown(f"### :{api.STATE_COLOR.get(state, 'gray')}[{d.get('state_ko', '상태 없음')}]")
    st.caption(d.get("reason", ""))
    if st.button("비상정지", type="primary", key="estop_side", icon=":material/block:", width="stretch"):
        try:
            api.post("/api/control/estop")
            st.toast("비상정지 명령을 보냈습니다.", icon=":material/block:")
        except api.ApiError as e:
            st.error(str(e))
    inf = d.get("infer") or {}
    tel = d.get("tel") or {}
    st.caption(f"추론: {'클라우드' if inf.get('mode') == 'CLOUD' else '장치 안 Jetson(엣지)'} · "
               f"전원: {'상용' if tel.get('ac', 1) else '배터리'} · {d.get('fps', 0)} FPS")
    # 새 알림은 화면 구석에 잠깐 띄움 (FR-AD-004)
    try:
        last = st.session_state.get("last_alert", None)
        rows = api.get("/api/alerts", since_id=last or 0, limit=5)
        if last is None:
            st.session_state["last_alert"] = rows[0]["id"] if rows else 0
        elif rows:
            st.session_state["last_alert"] = rows[0]["id"]
            for r in reversed(rows):
                st.toast(f"{api.ALERT_KO.get(r['kind'], r['kind'])}: {r['message']}", icon=api.ALERT_ICON.get(r["kind"], ":material/info:"))
    except api.ApiError:
        pass


# 개발·전시용 자동 로그인: 환경변수 FLARE_AUTOLOGIN="아이디:비밀번호" 가 있을 때만 동작합니다(평소에는 쓰지 않음).
if "token" not in st.session_state and os.environ.get("FLARE_AUTOLOGIN"):
    try:
        api.login(*os.environ["FLARE_AUTOLOGIN"].split(":", 1))
    except api.ApiError:
        pass

if "token" not in st.session_state:
    login_view()
    st.stop()

pages = [
    st.Page("views/live.py", title="실시간 감지 화면", icon=":material/videocam:", default=True),
    st.Page("views/control.py", title="운전 제어", icon=":material/power_settings_new:"),
    st.Page("views/history.py", title="진압 이력·알림", icon=":material/history:"),
    st.Page("views/tests.py", title="조준 방식 시험", icon=":material/target:"),
    st.Page("views/settings.py", title="설정·좌표 맞춤", icon=":material/tune:"),
]
nav = st.navigation(pages)
with st.sidebar:
    side_status()
    st.divider()
    st.caption(f"{st.session_state.get('username', '')} 로그인 중")
    if st.button("로그아웃", width="stretch"):
        st.session_state.clear()
        st.rerun()
nav.run()
