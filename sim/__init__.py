"""sim: 실물 없이 전체 흐름을 돌려 보는 가상 세계 (담당: 조찬웅).

- world.py      방·불·노즐·물줄기(포물선)·수조를 흉내 냄
- render.py     가상 CCTV 영상과 가상 열화상(32×24)을 그림
- fake_pico.py  Pico 2 펌웨어의 두뇌(firmware/pico2_drive/drive_core.py)를 PC 에서 그대로 실행
- scenarios.py  시험 상황 모음(실제 불, 사진 속 불, 영상 속 불, 난방기 ...)
- run_virtual_test.py  가상 시험 실행기
"""
