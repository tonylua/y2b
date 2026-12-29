"""环境配置加载：优先从 .env 读取，回退到 JSON 配置文件。

使用方式：
    from utils.config import get_config, get_llm_config, get_upload_config
    
    # 获取单个配置
    proxy = get_config('youtube_proxy')
    
    # 获取 LLM 配置
    llm = get_llm_config()
"""

import os
import json
from pathlib import Path
from typing import Any, Dict, Optional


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


def _load_dotenv(env_path: Optional[Path] = None) -> bool:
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


def _get_env(key: str, default: str = '') -> str:
    """获取环境变量，支持默认值。"""
    return os.environ.get(key, default)


def _get_bool(key: str, default: bool = False) -> bool:
    """获取布尔类型环境变量。"""
    val = os.environ.get(key, '').lower()
    if val in ('1', 'true', 'yes', 'on'):
        return True
    if val in ('0', 'false', 'no', 'off'):
        return False
    return default


def _get_int(key: str, default: int = 0) -> int:
    """获取整数类型环境变量。"""
    try:
        return int(os.environ.get(key, str(default)))
    except (ValueError, TypeError):
        return default


def _get_float(key: str, default: float = 0.0) -> float:
    """获取浮点数类型环境变量。"""
    try:
        return float(os.environ.get(key, str(default)))
    except (ValueError, TypeError):
        return default


# 缓存配置，避免重复读取
_config_cache: Optional[Dict[str, Any]] = None


def load_config() -> Dict[str, Any]:
    """加载所有配置，返回统一字典。优先 .env，回退到 JSON。"""
    global _config_cache
    if _config_cache is not None:
        return _config_cache

    # 先加载 .env
    _load_dotenv()

    config = {
        # YouTube / B 站代理
        'youtube_proxy': _get_env('Y2B_YOUTUBE_PROXY', 'socks5://127.0.0.1:10808'),
        'bili_proxy': _get_env('Y2B_BILI_PROXY', ''),

        # Cookie 同步
        'cookie_sync_interval': _get_int('Y2B_COOKIE_SYNC_INTERVAL', 600),
        'bili_cookie_sync_interval': _get_int('Y2B_BILI_COOKIE_SYNC_INTERVAL', 600),
        'cookie_auto_sync': _get_bool('Y2B_COOKIE_AUTO_SYNC', True),
        'bili_cookie_auto_sync': _get_bool('Y2B_BILI_COOKIE_AUTO_SYNC', True),

        # LLM 配置（优先 .env，其次 JSON）
        'llm': _load_llm_config(),

        # 上传配置（优先 .env，其次 JSON）
        'upload': _load_upload_config(),

        # 应用账户（优先 .env，其次 JSON）
        'app_accounts': _load_app_accounts(),

        # B 站 cookie（优先 .env，其次 JSON）
        'bili': _load_bili_config(),
    }

    _config_cache = config
    return config


def _load_json_config(filename: str) -> Dict[str, Any]:
    """加载 JSON 配置文件。"""
    path = Path(__file__).parent.parent.parent / 'config' / filename
    if not path.exists():
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _load_llm_config() -> Dict[str, Any]:
    """加载 LLM 配置：.env 优先，JSON 兜底。"""
    json_config = _load_json_config('_llm.json')

    # .env 覆盖
    enabled = _get_bool('LLM_ENABLED', json_config.get('enabled', False))
    provider = _get_env('LLM_PROVIDER', json_config.get('provider', 'deepseek'))
    base_url = _get_env('LLM_BASE_URL', json_config.get('base_url', ''))
    api_key = _get_env('LLM_API_KEY', json_config.get('api_key', ''))
    model = _get_env('LLM_MODEL', json_config.get('model', ''))

    # features
    features = json_config.get('features', {})
    features['term_extraction'] = _get_bool('LLM_FEATURE_TERM_EXTRACTION', features.get('term_extraction', True))
    features['context_translation'] = _get_bool('LLM_FEATURE_CONTEXT_TRANSLATION', features.get('context_translation', True))
    features['proofread'] = _get_bool('LLM_FEATURE_PROOFREAD', features.get('proofread', False))
    features['title_translation'] = _get_bool('LLM_FEATURE_TITLE_TRANSLATION', features.get('title_translation', True))

    # translation
    translation = json_config.get('translation', {})
    translation['mode'] = _get_env('LLM_TRANSLATION_MODE', translation.get('mode', 'sentence'))
    translation['max_line_chars'] = _get_int('LLM_TRANSLATION_MAX_LINE_CHARS', translation.get('max_line_chars', 40))
    translation['temperature'] = _get_float('LLM_TRANSLATION_TEMPERATURE', translation.get('temperature', 0.3))
    translation['max_tokens'] = _get_int('LLM_TRANSLATION_MAX_TOKENS', translation.get('max_tokens', 2048))

    return {
        'enabled': enabled,
        'provider': provider,
        'base_url': base_url,
        'api_key': api_key,
        'model': model,
        'features': features,
        'translation': translation,
    }


def _load_upload_config() -> Dict[str, Any]:
    """加载上传配置：.env 优先，JSON 兜底。"""
    json_config = _load_json_config('_upload.json')
    return {
        'season_id': _get_int('UPLOAD_SEASON_ID', json_config.get('season_id', 0)),
        'season_title': _get_env('UPLOAD_SEASON_TITLE', json_config.get('season_title', '')),
    }


def _load_app_accounts() -> Dict[str, str]:
    """加载应用账户：.env 优先，JSON 兜底。"""
    json_config = _load_json_config('_app_accounts.json')
    users = json_config.get('users', [{}])
    first_user = users[0] if users else {}
    return {
        'username': _get_env('APP_USERNAME', first_user.get('username', '')),
        'password': _get_env('APP_PASSWORD', first_user.get('password', '')),
    }


def _load_bili_config() -> Dict[str, Any]:
    """加载 B 站 cookie：.env 优先，JSON 兜底。"""
    json_config = _load_json_config('_bili_cookie.json')
    return {
        'uid': _get_env('BILI_UID', json_config.get('uid', '')),
        'sessdata': _get_env('BILI_SESSDATA', json_config.get('SESSDATA', '')),
        'bili_jct': _get_env('BILI_JCT', json_config.get('bili_jct', '')),
        'buvid3': _get_env('BILI_BUVID3', json_config.get('buvid3', '')),
        'user_name': _get_env('BILI_USER_NAME', json_config.get('user_name', '')),
    }


def get_config(key: str, default: Any = None) -> Any:
    """获取单个配置项，支持点号分隔的嵌套键。"""
    config = load_config()
    keys = key.split('.')
    value = config
    for k in keys:
        if isinstance(value, dict) and k in value:
            value = value[k]
        else:
            return default
    return value


def get_llm_config() -> Dict[str, Any]:
    """获取 LLM 配置。"""
    return load_config().get('llm', {})


def get_upload_config() -> Dict[str, Any]:
    """获取上传配置。"""
    return load_config().get('upload', {})


def get_bili_config() -> Dict[str, Any]:
    """获取 B 站配置。"""
    return load_config().get('bili', {})


def get_app_account() -> Dict[str, str]:
    """获取应用账户配置。"""
    return load_config().get('app_accounts', {})
