"""环境变量配置加载器：从 .env 文件读取配置，提供统一访问接口。"""

import os
from pathlib import Path
from typing import Optional


def _find_env_file() -> Optional[Path]:
    """查找 .env 文件，优先当前目录，其次项目根目录。"""
    candidates = [
        Path.cwd() / '.env',
        Path(__file__).parent.parent.parent / '.env',  # src/utils/ -> 项目根
        Path(__file__).parent.parent / '.env',         # src/ -> 项目根
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def load_dotenv(env_path: Optional[Path] = None) -> bool:
    """加载 .env 文件到环境变量。返回是否成功加载。"""
    if env_path is None:
        env_path = _find_env_file()
    if env_path is None:
        return False

    try:
        with open(env_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if '=' not in line:
                    continue
                key, _, value = line.partition('=')
                key = key.strip()
                value = value.strip()
                # 移除引号
                if value and value[0] in ('"', "'") and value[-1] == value[0]:
                    value = value[1:-1]
                os.environ[key] = value
        return True
    except Exception:
        return False


def get_env(key: str, default: str = '') -> str:
    """获取环境变量，支持默认值。"""
    return os.environ.get(key, default)


def get_bool(key: str, default: bool = False) -> bool:
    """获取布尔类型环境变量。"""
    val = os.environ.get(key, '').lower()
    if val in ('1', 'true', 'yes', 'on'):
        return True
    if val in ('0', 'false', 'no', 'off'):
        return False
    return default


def get_int(key: str, default: int = 0) -> int:
    """获取整数类型环境变量。"""
    try:
        return int(os.environ.get(key, str(default)))
    except (ValueError, TypeError):
        return default


def get_float(key: str, default: float = 0.0) -> float:
    """获取浮点数类型环境变量。"""
    try:
        return float(os.environ.get(key, str(default)))
    except (ValueError, TypeError):
        return default
