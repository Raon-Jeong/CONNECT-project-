"""backend.server: 관제 서버 (FastAPI + SQLite). 클라우드 쪽(시연: 팀 PC)에서 돕니다.

- db.py   테이블 정의와 저장·조회 (테이블명세서와 맞춰야 하는 곳)
- hub.py  판단부가 올린 상태·영상을 들고 있다가 화면에 내주는 곳
- app.py  API (화면이 부르는 주소)
- main.py 실행 진입점
"""
