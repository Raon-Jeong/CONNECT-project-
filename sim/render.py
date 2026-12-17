"""가상 CCTV(RGB)와 가상 열화상(32×24)을 그립니다."""
import math
import random

import cv2
import numpy as np

from .world import AMBIENT_C, World


class SimCamera:
    """핀홀 카메라. 세계 좌표(m, z 가 위) → 화면 좌표(픽셀)."""

    def __init__(self, ccfg: dict, w: int, h: int, hfov_deg: float):
        self.w, self.h = w, h
        self.pos = np.array([ccfg["x"], ccfg["y"], ccfg["z"]], dtype=np.float64)
        f = np.array(ccfg["look_at"], dtype=np.float64) - self.pos
        self.f = f / np.linalg.norm(f)
        r = np.cross(self.f, np.array([0.0, 0.0, 1.0]))
        self.r = r / np.linalg.norm(r)
        self.d = np.cross(self.f, self.r)
        self.fx = (w / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)

    def project(self, X, Y, Z=0.0):
        p = np.array([X, Y, Z], dtype=np.float64) - self.pos
        z = float(p @ self.f)
        if z <= 0.01:
            return None
        return (self.fx * float(p @ self.r) / z + self.w / 2.0, self.fx * float(p @ self.d) / z + self.h / 2.0, z)


class Renderer:
    def __init__(self, world: World, cfg: dict, seed: int = 1):
        self.world = world
        self.cfg = cfg
        self.w, self.h = int(cfg["image"]["width"]), int(cfg["image"]["height"])
        self.cams = {n: SimCamera(c, self.w, self.h, 96.0) for n, c in cfg["cameras"].items()}
        self.tcams = {n: SimCamera(c, 32, 24, 110.0) for n, c in cfg["cameras"].items()}
        self.rng = np.random.default_rng(seed)
        self.frame_no = 0
        self.bg = {n: self._background(c) for n, c in self.cams.items()}

    # ------------------------------------------------------------ 보정용 기준점
    def floor_markers(self):
        """바닥 기준점 9개(m). 실물에서는 격자 표적판의 교차점에 해당합니다."""
        W, D = self.cfg["site"]["room"]["width"], self.cfg["site"]["room"]["depth"]
        return [(W * i / 4, D * j / 4) for i in (1, 2, 3) for j in (1, 2, 3)]

    def marker_pixels(self, cam: str, thermal: bool = False):
        c = (self.tcams if thermal else self.cams)[cam]
        return [c.project(x, y, 0.0)[:2] for x, y in self.floor_markers()]

    # ------------------------------------------------------------ RGB
    def _background(self, cam: SimCamera) -> np.ndarray:
        img = np.full((self.h, self.w, 3), (52, 50, 48), np.uint8)
        W, D = self.cfg["site"]["room"]["width"], self.cfg["site"]["room"]["depth"]
        quad = [cam.project(x, y) for x, y in ((0, 0), (W, 0), (W, D), (0, D))]
        if all(quad):
            cv2.fillPoly(img, [np.array([q[:2] for q in quad], np.int32)], (86, 84, 80), cv2.LINE_AA)
        for k in range(0, 7):
            a, b = cam.project(W * k / 6, 0), cam.project(W * k / 6, D)
            c, d = cam.project(0, D * k / 6), cam.project(W, D * k / 6)
            for p, q in ((a, b), (c, d)):
                if p and q:
                    cv2.line(img, (int(p[0]), int(p[1])), (int(q[0]), int(q[1])), (70, 68, 66), 1, cv2.LINE_AA)
        return img

    def _flame(self, img, cam, f, seed):
        base = cam.project(f.x, f.y, 0.0)
        top = cam.project(f.x, f.y, 0.26 * f.strength + 0.02)
        side = cam.project(f.x + cam.r[0] * f.size / 2, f.y + cam.r[1] * f.size / 2, 0.0)
        if not (base and top and side):
            return
        hw = max(3.0, abs(side[0] - base[0]) * (0.6 + 0.4 * f.strength))
        rr = random.Random(seed)
        for scale, color in ((1.0, (0, 110, 255)), (0.62, (0, 205, 255)), (0.3, (190, 245, 255))):
            pts = []
            for k in range(9):
                t = k / 8.0
                wob = rr.uniform(-0.28, 0.28) * hw
                x = base[0] + (t * 2 - 1) * hw * scale + wob * scale
                y = base[1] - (base[1] - top[1]) * scale * (1 - abs(t * 2 - 1) ** 1.6) * rr.uniform(0.75, 1.0)
                pts.append((x, y))
            pts += [(base[0] + hw * scale, base[1] + 2), (base[0] - hw * scale, base[1] + 2)]
            cv2.fillPoly(img, [np.array(pts, np.int32)], color, cv2.LINE_AA)

    def rgb(self, cam_name: str) -> np.ndarray:
        cam = self.cams[cam_name]
        img = self.bg[cam_name].copy()
        w = self.world
        for f in w.fires:
            if f.kind == "heater":
                p, q = cam.project(f.x - 0.07, f.y, 0.16), cam.project(f.x + 0.07, f.y, 0.0)
                if p and q:
                    cv2.rectangle(img, (int(min(p[0], q[0])), int(p[1])), (int(max(p[0], q[0])), int(q[1])), (46, 44, 88), -1)
            elif f.visible and f.strength > 0.02:
                if f.kind == "photo":
                    seed = 7                                   # 사진: 늘 같은 모양
                elif f.kind == "video":
                    seed = 100 + (self.frame_no // 2) % 6      # 영상: 6장면이 되풀이
                else:
                    seed = self.frame_no * 31 + int(f.x * 100)  # 실제 불: 매번 다른 모양
                self._flame(img, cam, f, seed)
        for n in w.nozzles.values():
            if n.landing:
                tip = cam.project(n.x, n.y, w.h)
                lp = cam.project(n.landing[0], n.landing[1], 0.0)
                edge = cam.project(n.landing[0] + cam.r[0] * 0.05, n.landing[1] + cam.r[1] * 0.05, 0.0)
                if lp and edge:
                    r = max(3, int(abs(edge[0] - lp[0])))
                    cv2.ellipse(img, (int(lp[0]), int(lp[1])), (r, max(2, int(r * 0.6))), 0, 0, 360, (255, 250, 232), -1, cv2.LINE_AA)
                if tip and lp:
                    cv2.line(img, (int(tip[0]), int(tip[1])), (int(lp[0]), int(lp[1])), (150, 142, 132), 1, cv2.LINE_AA)
        noise = self.rng.integers(-3, 4, img.shape, dtype=np.int16)
        return np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)

    # ------------------------------------------------------------ 열화상
    def thermal(self, cam_name: str) -> np.ndarray:
        cam = self.tcams[cam_name]
        t = np.full((24, 32), AMBIENT_C, np.float32) + self.rng.normal(0, 0.25, (24, 32)).astype(np.float32)
        ys, xs = np.mgrid[0:24, 0:32]
        for f in self.world.fires:
            peak = f.temp * (0.35 + 0.65 * f.strength) if f.kind == "real" and f.burning else f.temp
            if peak <= AMBIENT_C + 1:
                continue
            p = cam.project(f.x, f.y, 0.08)
            if not p:
                continue
            g = np.exp(-(((xs + 0.5 - p[0]) ** 2 + (ys + 0.5 - p[1]) ** 2) / (2 * 0.9 ** 2)))
            t = np.maximum(t, AMBIENT_C + (peak - AMBIENT_C) * g.astype(np.float32))
        return t

    def tick(self) -> None:
        self.frame_no += 1


def thermal_to_bgr(temps: np.ndarray, scale: int = 10, lo: float = 15.0, hi: float = 120.0) -> np.ndarray:
    """온도 행렬을 색 그림으로(화면 표시용)."""
    n = np.clip((np.asarray(temps, np.float32) - lo) / (hi - lo), 0, 1)
    img = cv2.applyColorMap((n * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
    return cv2.resize(img, (temps.shape[1] * scale, temps.shape[0] * scale), interpolation=cv2.INTER_NEAREST)
