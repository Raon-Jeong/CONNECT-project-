# FS-C — AI 비전 화점 인식·자동 조준 분사 화재 초동 진압 장치 (팀 connect)

실내 천장형 시제품의 전체 코드입니다. 다섯 명이 같은 저장소에서 각자 폴더를 맡습니다.

| 폴더 | 내용 | 담당 |
|---|---|---|
| `common/`, `config/` | 공통 약속(설정, 자료형, Pico 통신 형식) — 통합 날 PM만 수정 | 정라온 |
| `firmware/` | Pico 2 구동 제한 펌웨어, Pico 2 W 열화상 전송 | 정라온 |
| `hw_tools/` | 하드웨어 점검 도구(서보·밸브·펌프·보정·차단 시험) | 정라온 |
| `backend/rpi/` | 판단부(상태 기계, 추론 전환, Pico 통신) — Raspberry Pi 5 | 정승건 |
| `backend/server/` | 관제 서버(FastAPI, SQLite) | 정승건 |
| `frontend/` | 관제 Web(Streamlit) | 정승민 |
| `ai/` | 데이터 도구, YOLO26 학습·평가·변환, 추론 서버 | 고은결 |
| `vision/` | 좌표 변환, 조준, 열화상 교차 확인, 실제 화염 판별, 착수점 | 조찬웅 |
| `sim/` | 가상 세계와 가상 시험 | 조찬웅 |
| `integration/`, `tests/` | 계약 점검, 통합 점검표, 자동 테스트 | 정라온(진행) · 전원 |

## 처음 10분

```
python -m venv .venv
.venv\Scripts\activate            (Windows)      source .venv/bin/activate   (macOS·Linux)
pip install -r requirements/frontend.txt
python -m pytest tests -q         → 28 passed
python -m backend.run_demo        → 서버 + 가상 장치
streamlit run frontend/app.py     → (다른 터미널) 화면. admin / flare1234
```

화면의 '운전 제어 → 운전 시작 → 가상 시험 조작 → 불 내기' 를 누르면
불 → 확정 → 조준 → 분사 → 소멸 확인 → 종료 → 이력 저장까지 실물 없이 볼 수 있습니다.

## 자주 쓰는 명령

| 하려는 일 | 명령 |
|---|---|
| 자동 테스트 | `python -m pytest tests -q` |
| 계약 점검(통합 날 첫 명령) | `python -m integration.contract_check` |
| 가상 시험 11종 | `python -m sim.run_virtual_test` |
| 조준 방식 비교(가상) | `python -m sim.run_virtual_test --aim --repeat 3` |
| 데모(서버 + 가상 장치) | `python -m backend.run_demo` |
| 관제 서버만 | `python -m backend.server.main` |
| 판단부(실물, Raspberry Pi) | `python -m backend.rpi.main` |
| 추론 서버 | `python -m ai.infer_server --weights best.pt --port 8100` |
| 하드웨어 점검 | `python -m hw_tools.hwtool monitor` (연습은 끝에 `--sim`) |
| 건식 미러(가상 화재 → 실물 서보) | `python -m backend.rpi.main --sim --fire-every 40 --autostart --local-infer color --mirror-pico` |
| 비화재 오경보율 | `python -m ai.eval.false_alarm --weights best.pt --dir data/raw/nofire_test` |

## 규칙

1. 자기 폴더만 고칩니다. `common/`, `config/default.yaml` 을 바꾸고 싶으면 PM에게 한 줄로 요청합니다.
2. 개인 설정(카메라 주소 등)은 `config/local.yaml` 에 적습니다(저장소에 올라가지 않음).
3. 매일 작업이 끝나면 자기 브랜치에 push 합니다. 통합 날 09:30 까지 push 한 것만 병합합니다.
4. 불·물·220 V 를 쓰는 작업은 반드시 2명 이상이 함께 합니다.
