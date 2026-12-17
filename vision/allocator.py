"""노즐 할당 (설계서 M4): 규칙 기반.
  ① 허용 각 안에서 닿는 노즐만  ② 화점까지 거리가 짧은 순  ③ 거리가 비슷하면 각도 여유가 큰 쪽 먼저
노즐 2개가 모두 닿으면 둘 다 써서 같은 발화점을 함께 타격합니다.
"""


def allocate(target_xy, models: dict, max_units: int = 2) -> list[dict]:
    """models = {"N1": NozzleModel, ...} → 쓸 노즐의 조준값 목록(가까운 순)."""
    cands = []
    for name, m in models.items():
        a = m.aim(target_xy[0], target_xy[1])
        if a["reachable"]:
            cands.append(a)
    cands.sort(key=lambda a: (round(a["dist"], 1), -a["margin"]))
    return cands[:max_units]
