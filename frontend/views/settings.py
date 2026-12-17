"""설정·좌표 맞춤·점검 (FR-AD-003, FR-CT-009/010, FR-DB-004, 유스케이스 FLARE_600)."""
import pandas as pd
import streamlit as st

import flare_api as api

st.title("설정·좌표 맞춤·점검")
t_set, t_cal, t_cov, t_acc = st.tabs(["판단 기준", "좌표 맞춤·건식 점검", "커버 영역", "계정"])

LABELS = {
    "confirm_window": ("확정 판정 프레임 수 (N)", 5, 30, 1),
    "confirm_hits": ("그중 검출 프레임 수 (M)", 3, 30, 1),
    "conf_fire": ("불꽃 신뢰도 하한", 0.1, 0.9, 0.05),
    "thermal_abs_c": ("고온부 절대 기준 (℃)", 40.0, 150.0, 5.0),
    "thermal_delta_c": ("배경 대비 온도 차 (℃)", 5.0, 60.0, 1.0),
    "reaim_max": ("재조준 한도 (회)", 0, 10, 1),
    "reaim_gain": ("재조준 보정 비율", 0.1, 1.0, 0.05),
    "target_radius_m": ("표적 반경 (m)", 0.05, 0.5, 0.01),
    "lost_sec": ("불꽃 미검출 판정 시간 (초)", 0.5, 5.0, 0.1),
    "sprinkler_after_sec": ("직분사 정지 후 스프링클러 (초)", 0.0, 20.0, 0.5),
    "recheck_sec": ("재확인 시간 (초)", 1.0, 10.0, 0.5),
    "event_timeout_sec": ("사건 최대 시간 (초)", 10.0, 180.0, 5.0),
}

with t_set:
    st.caption("판단 기준 수치는 모두 초기값이며 시험 결과로 바꿉니다(NFR-DE-004). 저장하면 장치에 바로 적용되고 변경 기록이 남습니다.")
    try:
        cur = api.get("/api/settings")
    except api.ApiError as e:
        api.show_error(e)
        st.stop()
    v = cur["values"]
    with st.form("settings"):
        cols = st.columns(3)
        new = {}
        for i, (k, (label, lo, hi, step)) in enumerate(LABELS.items()):
            new[k] = cols[i % 3].number_input(label, min_value=lo, max_value=hi, value=type(lo)(v[k]), step=step, key="s_" + k)
        c1, c2 = st.columns(2)
        new["aim_mode"] = c1.selectbox("조준 방식", ["feedback", "fixed"], index=0 if v["aim_mode"] == "feedback" else 1,
                                       format_func={"feedback": "피드백 조준(기본)", "fixed": "고정 조준(비교 시험용)"}.get)
        new["use_thermal"] = c2.checkbox("열화상 교차 확인 사용", value=bool(v["use_thermal"]))
        if st.form_submit_button("저장", type="primary"):
            if new["confirm_hits"] > new["confirm_window"]:
                st.error("검출 프레임 수(M)는 판정 프레임 수(N)보다 클 수 없습니다.")
            else:
                changed = {k: x for k, x in new.items() if x != v[k]}
                if not changed:
                    st.info("바뀐 값이 없습니다.")
                else:
                    try:
                        api.put("/api/settings", {"values": changed})
                        st.success("저장했습니다: " + ", ".join(f"{LABELS.get(k, (k,))[0]} = {x}" for k, x in changed.items()))
                    except api.ApiError as e:
                        api.show_error(e)
    if not cur["device_online"]:
        st.warning("장치가 연결되어 있지 않습니다. 저장한 값은 장치가 연결되면 전달됩니다.")

with t_cal:
    st.subheader("건식 점검")
    st.caption("건식 모드에서는 물 없이 서보만 움직입니다. 각도 범위를 확인할 때 켭니다.")
    d1, d2 = st.columns(2)
    if d1.button("건식 모드 켜기", width="stretch"):
        api.post("/api/calib/dry", {"values": {"on": True}})
        st.toast("건식 모드를 켰습니다.")
    if d2.button("건식 모드 끄기", width="stretch"):
        api.post("/api/calib/dry", {"values": {"on": False}})
        st.toast("건식 모드를 껐습니다.")
    st.divider()
    st.subheader("노즐 좌표 맞춤 (9위치 × 3회)")
    st.caption("시험 분사 1회마다 '쏜 각도'와 '물이 떨어진 바닥 좌표'를 한 줄씩 기록합니다. 6줄 이상이면 보정 회귀가 계산되고, 27줄이 권장입니다.")
    nz = st.radio("노즐", ["N1", "N2"], horizontal=True)
    try:
        cal = api.get(f"/api/calib/{nz}")
    except api.ApiError as e:
        api.show_error(e)
        st.stop()
    m = st.columns(3)
    m[0].metric("기록", f"{len(cal['rows'])} / {cal['need']} 줄")
    m[1].metric("보정 회귀", "계산됨" if cal["fit"] else "기록 부족")
    m[2].metric("회귀 오차", "-" if not cal["fit"] else f"{cal['fit']['rmse_deg']:.2f}°", "1° 이하면 양호", delta_color="off")
    if cal["fit"] and cal["fit"]["rmse_deg"] > 3:
        st.error("맞춤 오차가 기준(3°)보다 큽니다. 입력한 좌표를 확인하고 다시 측정하세요(유스케이스 예외 3a).")
    with st.form("shot", clear_on_submit=True):
        f = st.columns(5)
        pan = f[0].number_input("팬(°)", -90.0, 90.0, 0.0, 0.5)
        tilt = f[1].number_input("틸트(°)", 0.0, 55.0, 20.0, 0.5)
        q = f[2].number_input("유량(L/min)", 0.0, 1.2, 0.6, 0.05)
        lx = f[3].number_input("착수점 x(m)", -0.5, 3.0, 0.75, 0.01)
        ly = f[4].number_input("착수점 y(m)", -0.5, 3.0, 0.75, 0.01)
        if st.form_submit_button("기록 추가"):
            try:
                api.post(f"/api/calib/{nz}/shot", {"pan": pan, "tilt": tilt, "q": q, "land_x": lx, "land_y": ly})
                st.rerun()
            except api.ApiError as e:
                api.show_error(e)
    if cal["rows"]:
        st.dataframe(pd.DataFrame(cal["rows"]).rename(columns={"pan": "팬(°)", "tilt": "틸트(°)", "q": "유량", "land_x": "착수점 x", "land_y": "착수점 y"}),
                     width="stretch", hide_index=True)
        if st.button("이 노즐의 기록 비우기(백업 파일로 보관)"):
            api.delete(f"/api/calib/{nz}")
            st.rerun()

with t_cov:
    st.subheader("커버 영역 산출 (FR-CT-010)")
    st.caption("분사 속도 v = 유량 ÷ 노즐 단면적, 직사 거리 L = v × √(2e ÷ g), 커버 반경 r = min(√(L² − h²), h·tan θ)")
    c = st.columns(4)
    h = c[0].number_input("설치 높이 h (m)", 1.0, 5.0, 2.4, 0.1)
    flow = c[1].number_input("유량 (L/min)", 0.2, 5.0, 0.94, 0.02)
    ori = c[2].number_input("노즐 구멍 지름 (mm)", 0.5, 3.0, 1.0, 0.1)
    tilt_lim = c[3].number_input("틸트 한계 (°)", 20.0, 80.0, 55.0, 1.0)
    r = st.columns(2)
    rw = r[0].number_input("방 가로 (m)", 1.0, 50.0, 12.0, 0.5)
    rd = r[1].number_input("방 세로 (m)", 1.0, 50.0, 8.0, 0.5)
    try:
        cv = api.get("/api/coverage", height=h, flow=flow, orifice=ori, tilt=tilt_lim, room_w=rw, room_d=rd)
        k = st.columns(4)
        k[0].metric("분사 속도", f"{cv['speed_mps']} m/s")
        k[1].metric("직사 거리 L", f"{cv['range_m']} m")
        k[2].metric("커버 반경 r", f"{cv['radius_m']} m")
        k[3].metric("필요한 유닛 수(어림)", cv["units"])
        st.caption("설계 계산값입니다. 유량·사거리를 실측한 뒤 확정합니다.")
    except api.ApiError as e:
        api.show_error(e)

with t_acc:
    st.subheader("비밀번호 변경")
    with st.form("pw", clear_on_submit=True):
        old = st.text_input("현재 비밀번호", type="password")
        n1 = st.text_input("새 비밀번호 (8자 이상)", type="password")
        n2 = st.text_input("새 비밀번호 확인", type="password")
        if st.form_submit_button("변경"):
            if n1 != n2:
                st.error("새 비밀번호가 서로 다릅니다.")
            else:
                try:
                    api.post("/api/password", {"old": old, "new": n1})
                    st.success("비밀번호를 바꿨습니다.")
                except api.ApiError as e:
                    api.show_error(e)
