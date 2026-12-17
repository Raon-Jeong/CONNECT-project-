"""조준 방식 비교 시험 (FR-CT-011, FR-DB-003, 유스케이스 FLARE_700): 고정 조준 ↔ 피드백 조준."""
import time

import pandas as pd
import streamlit as st

import flare_api as api

st.title("조준 방식 비교 시험")
st.caption("화점 대신 '지정한 바닥 좌표'를 표적으로 조준·분사하고 도달 여부·오차·소요시간을 기록합니다. "
           "목표: 표적(지름 30 cm) 도달률 80% 이상이며 고정 조준보다 높을 것 (NFR-TS-003).")

GRID = [(round(1.5 * i / 4, 3), round(1.5 * j / 4, 3)) for j in (3, 2, 1) for i in (1, 2, 3)]

with st.container(border=True):
    st.subheader("시험 1회 실행")
    c = st.columns([1.2, 1.6, 1, 1.4])
    mode = c[0].radio("조준 방식", ["feedback", "fixed"], format_func={"feedback": "피드백 조준(착수점 재조준)", "fixed": "고정 조준(한 번만)"}.get)
    pos = c[1].selectbox("화점 위치 (9곳)", GRID, format_func=lambda p: f"x {p[0]:.2f} m, y {p[1]:.2f} m")
    nz = c[2].selectbox("노즐", ["N1", "N2"])
    note = c[3].text_input("메모(거리 단계 등)", "")
    if st.button("시험 시작", type="primary"):
        try:
            api.post("/api/tests/run", {"mode": mode, "x": pos[0], "y": pos[1], "nozzle": nz, "note": note})
            with st.spinner("조준·분사 중..."):
                time.sleep(6)
            st.rerun()
        except api.ApiError as e:
            api.show_error(e)

try:
    met = api.get("/api/metrics")
    rows = api.get("/api/tests", limit=500)
except api.ApiError as e:
    api.show_error(e)
    st.stop()

st.subheader("방식별 결과 비교")
a = met["aim"]
c = st.columns(2)
for i, (m, ko) in enumerate((("fixed", "고정 조준"), ("feedback", "피드백 조준"))):
    with c[i].container(border=True):
        st.markdown(f"**{ko}** — 시험 {a[m]['n']}회")
        x = st.columns(3)
        x[0].metric("도달률", "-" if a[m]["reach_rate"] is None else f"{a[m]['reach_rate'] * 100:.0f} %")
        x[1].metric("평균 오차", "-" if a[m]["mean_error_m"] is None else f"{a[m]['mean_error_m'] * 100:.1f} cm")
        x[2].metric("평균 소요", "-" if a[m]["mean_elapsed_s"] is None else f"{a[m]['mean_elapsed_s']:.1f} 초")
fx, fb = a["fixed"]["reach_rate"], a["feedback"]["reach_rate"]
if fx is not None and fb is not None:
    if fb >= 0.8 and fb > fx:
        st.success(f"목표 달성: 피드백 {fb * 100:.0f} % ≥ 80 % 이고 고정 {fx * 100:.0f} % 보다 높음")
    else:
        st.warning(f"목표 미달: 피드백 {fb * 100:.0f} %, 고정 {fx * 100:.0f} % (피드백이 80 % 이상이며 고정보다 높아야 함)")
    st.bar_chart(pd.DataFrame({"도달률(%)": [fx * 100, fb * 100]}, index=["고정 조준", "피드백 조준"]))
f = met["false"]
st.caption(f"기록된 시험 {f['tests']}건 중 오경보 표시 {f['false_alarm']}건, 오분사 표시 {f['false_spray']}건")

st.subheader("시험 기록")
if not rows:
    st.info("아직 시험 기록이 없습니다.")
else:
    df = pd.DataFrame([{"번호": r["id"], "시각": api.when(r["ts"]), "방식": "피드백" if r["aim_mode"] == "feedback" else "고정",
                        "노즐": r["nozzle"], "x": r["target_x"], "y": r["target_y"], "거리(m)": r["dist"],
                        "도달": "O" if r["reached"] else "X", "오차(cm)": None if r["error_m"] is None else round(r["error_m"] * 100, 1),
                        "소요(초)": r["elapsed_s"], "재조준": r["reaim_count"], "오경보": r["false_alarm"], "오분사": r["false_spray"],
                        "메모": r["note"]} for r in rows])
    st.dataframe(df, width="stretch", hide_index=True)
    with st.expander("판독 결과 고치기 (젖음 센서·눈으로 본 결과와 다를 때)"):
        e = st.columns([1, 1, 1, 1, 2, 1])
        tid = e[0].selectbox("번호", [r["id"] for r in rows])
        reached = e[1].selectbox("도달", [1, 0], format_func={1: "O", 0: "X"}.get)
        fa = e[2].selectbox("오경보", [0, 1])
        fs = e[3].selectbox("오분사", [0, 1])
        memo = e[4].text_input("메모", key="memo_patch")
        e[5].write("")
        if e[5].button("저장"):
            try:
                api.patch(f"/api/tests/{tid}", {"reached": reached, "false_alarm": fa, "false_spray": fs, "note": memo})
                st.rerun()
            except api.ApiError as ex:
                api.show_error(ex)
