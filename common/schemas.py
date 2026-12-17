"""파트 사이에 주고받는 자료형.

- Detection : 추론 결과 한 개 (고은결·조찬웅 → 정승건)
- 상태 이름 : 판단부 상태 기계 (정승건 → 정승민)
"""
from dataclasses import asdict, dataclass

CLASSES = ("fire", "smoke", "landing")  # 불꽃, 연기, 착수점(물이 닿은 곳)


@dataclass
class Detection:
    cls: str        # "fire" | "smoke" | "landing"
    conf: float     # 0~1
    x1: float
    y1: float
    x2: float
    y2: float       # 화면 픽셀 좌표 (왼쪽 위, 오른쪽 아래)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["conf"] = round(float(d["conf"]), 3)
        for k in ("x1", "y1", "x2", "y2"):
            d[k] = round(float(d[k]), 1)
        return d

    @staticmethod
    def from_dict(d: dict) -> "Detection":
        return Detection(str(d["cls"]), float(d["conf"]), float(d["x1"]), float(d["y1"]), float(d["x2"]), float(d["y2"]))

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2, (self.y1 + self.y2) / 2)

    @property
    def bottom_center(self) -> tuple[float, float]:
        """박스 밑변 중앙 — 불이 바닥에 닿는 점으로 보고 바닥 좌표 변환에 씁니다."""
        return ((self.x1 + self.x2) / 2, self.y2)

    @property
    def area(self) -> float:
        return max(0.0, self.x2 - self.x1) * max(0.0, self.y2 - self.y1)


# 판단부 상태 (요구사항 FR-CT-008). 화면에는 STATE_KO 의 한글을 씁니다.
STATES = ("STOPPED", "IDLE", "CANDIDATE", "CONFIRMED", "AIM", "SPRAY", "REAIM",
          "EXT_CHECK", "SPRINKLER", "RECHECK", "DONE", "ESTOP", "CUTOFF")
STATE_KO = {
    "STOPPED": "정지", "IDLE": "대기(감시)", "CANDIDATE": "후보", "CONFIRMED": "확정",
    "AIM": "조준", "SPRAY": "분사", "REAIM": "재조준", "EXT_CHECK": "소멸 확인",
    "SPRINKLER": "스프링클러", "RECHECK": "재확인", "DONE": "종료",
    "ESTOP": "비상정지(Web)", "CUTOFF": "차단(하드웨어)",
}
RESULTS = ("SUCCESS", "FAIL_REAIM", "FAIL_TIMEOUT", "FAIL_VOLUME", "ABORT")
RESULT_KO = {"SUCCESS": "진압 성공", "FAIL_REAIM": "미진압(재조준 한도)", "FAIL_TIMEOUT": "미진압(시간 초과)",
             "FAIL_VOLUME": "미진압(분사량 한도)", "ABORT": "중단"}
ALERT_KINDS = ("CONFIRMED", "SUPPRESSED", "FAILED", "CUTOFF", "INFER_SWITCH", "POWER", "SMOKE", "REJECTED", "INFO")
