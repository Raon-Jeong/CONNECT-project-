"""backend.rpi: Raspberry Pi 5 에서 도는 판단부.

- decision.py   상태 기계(두뇌)
- runner.py     한 바퀴 = 영상 받기 → 추론 → 판단 → Pico 명령 → 서버 보고
- sources.py    영상·열화상 입력(가상 / RTSP / 영상 파일 / UDP 열화상)
- infer_client.py  클라우드 ↔ Jetson 추론 전환(heartbeat)
- pico_link.py  Pico 2 USB 직렬 통신
- uplink.py     관제 서버와 주고받기(두절 중 로컬 저장)
- main.py       실행 진입점
"""
