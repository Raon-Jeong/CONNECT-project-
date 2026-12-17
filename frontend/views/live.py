"""실시간 감지 화면 (FR-AD-001, 유스케이스 FLARE_400): 영상·열화상·검출 결과로 '왜 작동했는지'를 한눈에."""
import streamlit as st

import flare_api as api

st.title("실시간 감지 화면")


@st.fragment(run_every=0.7)
def live() -> None:
    try:
        s = api.get("/api/status")
    except api.ApiError as e:
        api.show_error(e)
        return
    d = s.get("status") or {}
    if not d:
        st.warning("장치가 아직 상태를 보내지 않았습니다. 판단부(또는 데모)가 켜져 있는지 확인하세요.")
        return
    tel, inf, fire = d.get("tel") or {}, d.get("infer") or {}, d.get("fire") or {}

    # ---- 맨 위: 지금 상태와 작동 사유
    a, b, c, e = st.columns([1.3, 1, 1, 1])
    a.metric("장치 상태", d.get("state_ko", "-"), f"{d.get('since', 0)}초째", delta_color="off")
    b.metric("화점 판별", d.get("verdict_ko", "-"), f"{d.get('hits', 0)}/{d.get('window', 10)} 프레임", delta_color="off")
    c.metric("열화상 최고", "-" if fire.get("max_c") is None else f"{fire['max_c']:.0f} ℃",
             "고온부 겹침" if fire.get("hot") else "겹침 없음", delta_color="off")
    e.metric("추론 위치", "클라우드" if inf.get("mode") == "CLOUD" else "Jetson(엣지)", f"{inf.get('latency_ms', 0):.0f} ms", delta_color="off")
    st.info("작동 사유: " + (d.get("reason") or "-"))

    # ---- 영상: 카메라 2조 (왼쪽 CCTV, 오른쪽 열화상)
    for cam in ("C1", "C2"):
        v, t = st.columns([2, 1])
        img, age = api.image("frame", cam)
        if img is None:
            v.warning(f"{cam} 영상 없음")
        else:
            v.image(img, caption=f"{cam} CCTV — 빨간 박스: 불꽃, 초록 십자: 화점, 하늘색 원: 착수점", width="stretch")
            if age and age > 3:
                v.error(f"{cam} 영상이 {age:.0f}초 전 것입니다(끊김).")
        timg, tage = api.image("thermal", cam)
        if timg is None:
            t.warning(f"{cam} 열화상 없음")
        else:
            t.image(timg, caption=f"{cam} 열화상 (밝을수록 뜨거움)", width="stretch")

    # ---- 분사 장치
    st.subheader("분사 장치")
    units = d.get("units") or {}
    ang = tel.get("ang", [0, 0, 0, 0])
    cols = st.columns(2)
    for i, name in enumerate(("N1", "N2")):
        u = units.get(name)
        with cols[i].container(border=True):
            st.markdown(f"**노즐 {name}**" + (" — 사용 중" if u else ""))
            st.write(f"팬 {ang[2 * i]:.1f}° · 틸트 {ang[2 * i + 1]:.1f}° · 직분사 밸브 {'열림' if tel.get('vj', [0, 0])[i] else '닫힘'} · "
                     f"스프링클러 밸브 {'열림' if tel.get('vs', [0, 0])[i] else '닫힘'}")
            if u:
                err = "-" if u["err"] is None else f"{u['err'] * 100:.0f} cm"
                st.write(f"조준점 ({u['aim'][0]:.2f}, {u['aim'][1]:.2f}) m · 착수점 오차 {err} · 재조준 {u['reaim']}회 · 유량 목표 {u['q']:.2f} L/min")

    # ---- 계측·전원·통신 (FR-SN-001~003)
    st.subheader("계측·전원·통신")
    m = st.columns(6)
    lv = tel.get("lvl", [1, 0])
    m[0].metric("직분사 (L/min)", f"{tel.get('qb', 0):.2f}")
    m[1].metric("스프링클러 (L/min)", f"{tel.get('qa', 0):.2f}")
    m[2].metric("이번 분사량 (L)", f"{tel.get('vol', 0):.2f}")
    m[3].metric("물탱크", "정상" if lv[0] else "저수위", "가득" if lv[1] else None, delta_color="off")
    m[4].metric("전원", "상용" if tel.get("ac", 1) else "배터리", f"{tel.get('vbat', 0):.1f} V", delta_color="off")
    m[5].metric("구동 전원(K1)", "투입" if tel.get("k1", 1) else "차단", f"{tel.get('vrail', 0):.1f} V", delta_color="off")
    if tel.get("flt") or tel.get("hard"):
        st.error(f"Pico 고장 표시: {tel.get('flt') or ''} {tel.get('hard') or ''}")
    if d.get("backlog"):
        st.caption(f"서버로 아직 올리지 못한 기록 {d['backlog']}건")

    # ---- 최근 알림
    st.subheader("최근 알림")
    try:
        for r in api.get("/api/alerts", limit=6):
            st.write(f"`{api.when(r['ts'])}` **{api.ALERT_KO.get(r['kind'], r['kind'])}** — {r['message']}")
    except api.ApiError as e:
        api.show_error(e)


live()
