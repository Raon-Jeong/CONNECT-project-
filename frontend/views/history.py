"""진압 이력·알림 (FR-DB-001/002, FR-AD-004, 유스케이스 FLARE_500)."""
import datetime as dt

import pandas as pd
import streamlit as st

import flare_api as api

st.title("진압 이력·알림")
tab_ev, tab_al, tab_log = st.tabs(["진압 이력", "알림", "전원·통신 이력"])

with tab_ev:
    c = st.columns([1, 1, 1, 1])
    d_from = c[0].date_input("시작일", dt.date.today() - dt.timedelta(days=30))
    d_to = c[1].date_input("종료일", dt.date.today())
    res = c[2].selectbox("결과", ["", "SUCCESS", "FAIL_REAIM", "FAIL_TIMEOUT", "FAIL_VOLUME", "ABORT"],
                         format_func=lambda v: {"": "전체", "SUCCESS": "진압 성공", "FAIL_REAIM": "미진압(재조준 한도)",
                                                "FAIL_TIMEOUT": "미진압(시간 초과)", "FAIL_VOLUME": "미진압(분사량 한도)", "ABORT": "중단"}[v])
    c[3].write("")
    c[3].button("새로 고침", width="stretch")
    try:
        t0 = dt.datetime.combine(d_from, dt.time.min).timestamp()
        t1 = dt.datetime.combine(d_to, dt.time.max).timestamp()
        rows = api.get("/api/events", t_from=t0, t_to=t1, result=res, limit=500)
        met = api.get("/api/metrics")
    except api.ApiError as e:
        api.show_error(e)
        rows, met = [], None
    if met:
        ev = met["events"]
        m = st.columns(4)
        m[0].metric("진압 시도", ev["n"])
        m[1].metric("진압 성공률", "-" if ev["success_rate"] is None else f"{ev['success_rate'] * 100:.0f} %")
        m[2].metric("확정→분사 평균", "-" if ev["mean_spray_delay_s"] is None else f"{ev['mean_spray_delay_s']:.1f} 초", "목표 5초 이내", delta_color="off")
        m[3].metric("확정→분사 최대", "-" if ev["max_spray_delay_s"] is None else f"{ev['max_spray_delay_s']:.1f} 초")
    if not rows:
        st.info("조건에 맞는 이력이 없습니다.")
    else:
        df = pd.DataFrame([{"번호": r["id"], "확정 시각": api.when(r["confirmed_at"]), "결과": r["result_ko"],
                            "화점 x": r["fire_x"], "화점 y": r["fire_y"], "노즐": r["nozzles"],
                            "분사(초)": r["spray_sec"], "분사량(L)": r["volume_l"], "재조준": r["reaim_count"],
                            "조준 방식": "피드백" if r["aim_mode"] == "feedback" else "고정",
                            "추론": "클라우드" if r["infer_mode"] == "CLOUD" else "엣지"} for r in rows])
        st.dataframe(df, width="stretch", hide_index=True)
        sel = st.selectbox("자세히 볼 이력 번호", [r["id"] for r in rows])
        r = next(x for x in rows if x["id"] == sel)
        with st.container(border=True):
            a, b = st.columns(2)
            a.write(f"**확정 시각** {api.when(r['confirmed_at'])}  \n**종료 시각** {api.when(r['ended_at'])}  \n"
                    f"**화점 위치** ({r['fire_x']}, {r['fire_y']}) m  \n**본 카메라** {r['cams']}  \n**열화상 최고** {r['max_c'] and round(r['max_c'])} ℃")
            b.write(f"**결과** {r['result_ko']} ({r['note']})  \n**분사 시간·분사량** {r['spray_sec']} 초 · {r['volume_l']} L  \n"
                    f"**재조준 횟수** {r['reaim_count']} 회  \n**착수점 오차** {'-' if r['error_m'] is None else str(round(r['error_m'] * 100)) + ' cm'}  \n"
                    f"**확정→분사 지연** {r['spray_delay_s']} 초")
        st.subheader("그래프")
        g = pd.DataFrame(rows)
        g["날짜"] = pd.to_datetime(g["confirmed_at"], unit="s").dt.strftime("%m-%d")
        g1, g2 = st.columns(2)
        g1.caption("날짜별 결과 건수")
        g1.bar_chart(g.groupby(["날짜", "result_ko"]).size().unstack(fill_value=0))
        g2.caption("이력별 분사량(L)과 분사 시간(초)")
        g2.line_chart(g.sort_values("id").set_index("id")[["volume_l", "spray_sec"]].rename(columns={"volume_l": "분사량(L)", "spray_sec": "분사(초)"}))

with tab_al:
    try:
        al = api.get("/api/alerts", limit=200)
    except api.ApiError as e:
        api.show_error(e)
        al = []
    kinds = st.multiselect("종류", sorted({a["kind"] for a in al}), format_func=lambda k: api.ALERT_KO.get(k, k))
    for a in al:
        if kinds and a["kind"] not in kinds:
            continue
        col1, col2 = st.columns([8, 1])
        col1.write(f"`{api.when(a['ts'])}` **{api.ALERT_KO.get(a['kind'], a['kind'])}** — {a['message']}")
        if not a["ack"] and col2.button("확인", key=f"ack{a['id']}"):
            api.post(f"/api/alerts/{a['id']}/ack")
            st.rerun()

with tab_log:
    st.caption("상용 전원 ↔ 배터리, 클라우드 ↔ 엣지 추론 전환 기록 (유스케이스 FLARE_800)")
    try:
        lg = api.get("/api/logs", limit=200)
        st.dataframe([{"시각": api.when(r["ts"]), "구분": {"POWER": "전원", "INFER": "추론 위치"}.get(r["kind"], r["kind"]), "내용": r["detail"]} for r in lg],
                     width="stretch", hide_index=True)
        sn = api.get("/api/sensors", limit=240)
        if sn:
            s = pd.DataFrame(sn)
            s["시각"] = pd.to_datetime(s["ts"], unit="s") + pd.Timedelta(hours=9)
            st.caption("배터리·구동 레일 전압 (5초 간격 기록)")
            st.line_chart(s.set_index("시각")[["vbat", "vrail"]].rename(columns={"vbat": "배터리(V)", "vrail": "구동 레일(V)"}))
    except api.ApiError as e:
        api.show_error(e)
