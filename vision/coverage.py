"""커버 영역 산출 (요구사항 FR-CT-010).
  분사 속도 v = Q ÷ A,  직사 거리 L = v × √(2e ÷ g),  커버 반경 r = min(√(L² − h²), h·tan θ)

직접 실행:  python -m vision.coverage --flow 0.94 --height 2.4
"""
import argparse
import math

from .aiming import flow_to_speed, straight_range


def cover_radius(h: float, L: float, tilt_limit_deg: float = 55.0) -> float:
    by_range = math.sqrt(max(L * L - h * h, 0.0))
    by_tilt = h * math.tan(math.radians(tilt_limit_deg))
    return min(by_range, by_tilt)


def units_needed(room_w: float, room_d: float, r: float) -> int:
    """정사각 격자로 배치할 때 필요한 유닛 수(어림). 한 유닛이 한 변 r·√2 인 정사각형을 덮는다고 봄."""
    if r <= 0:
        return 0
    side = r * math.sqrt(2.0)
    return math.ceil(room_w / side) * math.ceil(room_d / side)


def main() -> None:
    ap = argparse.ArgumentParser(description="커버 반경 계산")
    ap.add_argument("--flow", type=float, default=0.94, help="노즐 1개 유량 L/min")
    ap.add_argument("--orifice", type=float, default=1.0, help="노즐 구멍 지름 mm")
    ap.add_argument("--height", type=float, default=2.4, help="설치 높이 m")
    ap.add_argument("--drop", type=float, default=0.15, help="허용 낙하 m")
    ap.add_argument("--tilt", type=float, default=55.0, help="틸트 한계 도")
    ap.add_argument("--room", type=float, nargs=2, default=None, metavar=("가로", "세로"))
    a = ap.parse_args()
    v = flow_to_speed(a.flow, a.orifice)
    L = straight_range(v, a.drop)
    r = cover_radius(a.height, L, a.tilt)
    print(f"분사 속도 v = {v:.1f} m/s")
    print(f"직사 거리 L = {L:.2f} m")
    print(f"커버 반경 r = {r:.2f} m (설치 높이 {a.height} m, 틸트 한계 {a.tilt:.0f}도)")
    if a.room:
        print(f"방 {a.room[0]} x {a.room[1]} m 에 필요한 유닛 수(어림) = {units_needed(a.room[0], a.room[1], r)}")


if __name__ == "__main__":
    main()
