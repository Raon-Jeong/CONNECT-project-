"""운전 제어 (FR-AD-002, FR-SF-001/004/005, 유스케이스 FLARE_200·300)."""
import streamlit as st

import flare_api as api

st.title("운전 제어")


def send(action: str, label: str) -> None:
    try:
        r = api.post(f"/api/control/{action}")
        st.toast(f"'{label}' 명령을 보냈습니다." + ("" if r["device_online"] else " (장치가 연결되면 전달됩니다)"))
    except api.ApiError as e:
        api.show_error(e)


@st.fragment(run_every=1.0)
def panel() -> None:
    try:
        s = api.get("/api/status")
    except api.ApiError as e:
        api.show_error(e)
        return
    d = s.get("status") or {}
    state = d.get("state", "STOPPED")
    st.markdown(f"## 현재 상태: :{api.STATE_COLOR.get(state, 'gray')}[{d.get('state_ko', '-')}]")
    if state in ("ESTOP", "CUTOFF"):
        st.error(f"차단 원인: {d.get('cut_cause') or '-'}")
    if state == "CUTOFF":
        st.warning("하드웨어 차단 상태입니다. 현장을 확인한 뒤 비상정지 버튼을 돌려 풀고, 제어함의 RESET 버튼을 눌러야 구동 전원이 다시 들어옵니다.")

    c = st.columns(4)
    if c[0].button("운전 시작", icon=":material/play_arrow:", disabled=state != "STOPPED", width="stretch"):
        send("start", "운전 시작")
    if c[1].button("정지", icon=":material/stop:", disabled=state in ("STOPPED", "ESTOP", "CUTOFF"), width="stretch"):
        send("stop", "정지")
    if c[2].button("초기화", icon=":material/restart_alt:", help="노즐을 기준 각도로 되돌리고 대기 상태로", disabled=state in ("ESTOP", "CUTOFF"), width="stretch"):
        send("reset", "초기화")
    if c[3].button("비상정지", icon=":material/block:", type="primary", width="stretch"):
        send("estop", "비상정지")
    if state == "ESTOP":
        st.divider()
        st.write("Web 비상정지 상태입니다. **현장을 확인한 뒤** 아래를 눌러야 다시 운전할 수 있습니다(재가동 확인).")
        ok = st.checkbox("현장을 확인했습니다")
        if st.button("재가동 확인", disabled=not ok):
            send("estop_release", "재가동 확인")

    if s.get("demo"):
        st.divider()
        with st.expander("가상 시험 조작 (데모 실행 중에만 보임)", expanded=True):
            st.caption("실물 없이 상황을 만들어 봅니다. 불은 바닥 좌표(m)로 지정합니다. 시험 프레임은 가로 1.5 × 세로 1.5 m.")
            f = st.columns([1, 1, 1.4, 1])
            x = f[0].number_input("x (m)", 0.1, 1.4, 0.9, 0.05)
            y = f[1].number_input("y (m)", 0.1, 1.4, 0.6, 0.05)
            kind = f[2].selectbox("종류", ["real", "photo", "video", "heater"],
                                  format_func={"real": "실제 불", "photo": "사진 속 불", "video": "영상 속 불", "heater": "열원(불꽃 없음)"}.get)
            if f[3].button("불 내기", width="stretch"):
                api.post("/sim/fire", {"values": {"x": x, "y": y, "kind": kind}})
            try:
                ss = api.get("/sim/state")
            except api.ApiError:
                ss = {}
            g = st.columns(4)
            if g[0].button("모두 지우기", width="stretch"):
                api.post("/sim/clear")
            if g[1].button("클라우드 " + ("끊기" if ss.get("cloud_ok", True) else "복구"), width="stretch"):
                api.post("/sim/set", {"values": {"cloud_ok": not ss.get("cloud_ok", True)}})
            if g[2].button("상용 전원 " + ("끊기(정전)" if ss.get("ac", True) else "복구"), width="stretch"):
                api.post("/sim/set", {"values": {"ac": not ss.get("ac", True)}})
            if g[3].button("비상정지 버튼 " + ("누르기" if ss.get("k1", True) else "풀고 RESET"), width="stretch"):
                api.post("/sim/set", {"values": {"k1": not ss.get("k1", True)}})
            st.caption(f"가상 물탱크 {ss.get('level_l', '-')} L · 불 {len(ss.get('fires', []))}개")


panel()

st.divider()
st.subheader("운전 명령·설정 변경 기록")
try:
    rows = api.get("/api/audit", limit=30)
    st.dataframe([{"시각": api.when(r["ts"]), "사용자": r["username"], "동작": r["action"], "내용": r["detail"]} for r in rows],
                 width="stretch", hide_index=True)
except api.ApiError as e:
    api.show_error(e)
