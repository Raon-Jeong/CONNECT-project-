"""vision: 판단에 쓰는 계산 모듈 (담당: 조찬웅).

- homography.py   화면 좌표 → 바닥 좌표
- aiming.py       바닥 좌표 → 노즐 팬·틸트 각도, 유량 / 착수점 재조준
- calib.py        9위치 × 3회 시험 분사 기록으로 보정 회귀
- thermal.py      열화상 고온부와 RGB 박스 겹침 확인
- flame_verify.py 사진·영상 속 불 제외(시간 변화)
- landing.py      착수점(물이 닿은 곳) 찾기
- allocator.py    노즐 할당
- coverage.py     커버 반경 계산

판단부(backend/rpi)는 이 함수들을 불러 쓰기만 합니다. 함수 이름과 입출력은 바꾸지 말고 속만 고칩니다.
"""
