"""설정 읽기. config/default.yaml 위에 config/local.yaml(있으면)을 덮어씁니다."""
import copy
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(extra: dict | None = None) -> dict:
    """기본 설정 + local.yaml + (환경변수 FLARE_CONFIG 파일) + extra 순으로 덮어쓴 dict 를 돌려줍니다."""
    with open(CONFIG_DIR / "default.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    for p in (CONFIG_DIR / "local.yaml", os.environ.get("FLARE_CONFIG")):
        if p and Path(p).exists():
            with open(p, encoding="utf-8") as f:
                cfg = _merge(cfg, yaml.safe_load(f) or {})
    if extra:
        cfg = _merge(cfg, extra)
    return cfg


def nozzle_names(cfg: dict) -> list[str]:
    return sorted(cfg["nozzles"], key=lambda n: cfg["nozzles"][n]["id"])
