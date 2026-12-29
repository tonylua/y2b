"""Flask 应用工厂：创建并配置 Flask app。"""

import os
import re
import sys
import logging
import secrets
from datetime import datetime
from functools import wraps

# ---- 文件日志 ----
LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs')
os.makedirs(LOG_DIR, exist_ok=True)
_log_file = os.path.join(LOG_DIR, f"app_{datetime.now().strftime('%Y%m%d')}.log")

class _Tee:
    def __init__(self, stream, file):
        self.stream = stream
        self.file = file
    def write(self, data):
        self.stream.write(data)
        try:
            self.file.write(data)
            self.file.flush()
        except Exception:
            pass
    def flush(self):
        self.stream.flush()
        try:
            self.file.flush()
        except Exception:
            pass
    def __getattr__(self, name):
        return getattr(self.stream, name)

_log_fp = open(_log_file, 'a', encoding='utf-8', buffering=1)
sys.stdout = _Tee(sys.stdout, _log_fp)
sys.stderr = _Tee(sys.stderr, _log_fp)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    handlers=[
        logging.FileHandler(_log_file, encoding='utf-8'),
        logging.StreamHandler(sys.stdout),
    ],
)
logging.getLogger('werkzeug').setLevel(logging.INFO)
logging.getLogger('urllib3').setLevel(logging.WARNING)

from flask import Flask, session, request, flash, redirect, url_for, jsonify
from controllers.login import login_controller
from controllers.download import download_controller
from controllers.upload import upload_controller
from controllers.delete import delete_controller
from controllers.list import list_controller
from controllers.pending import fetch_pending_list
from utils.progress import download_progress
from utils.sys import clean_all_temp_video_files, ensure_yt_dlp_updated


def create_app():
    """创建 Flask 应用实例。"""
    clean_all_temp_video_files()
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ensure_yt_dlp_updated()

    try:
        from upgrade_bilibili_api import main as upgrade_bilibili_api_main
        print("正在检查 bilibili-api-python 版本...")
        upgrade_bilibili_api_main()
    except Exception as e:
        print(f"bilibili-api-python 升级检查失败: {e}")

    # B 站 cookie 预检（用真实投稿接口 archive/pre，verify_cookie 的页面检查不可靠）
    try:
        import requests
        from utils.account import AccountUtil, ensure_bili_cookies
        from utils.sys import join_root_path
        bili = AccountUtil(config_path=join_root_path("config/_bili_cookie.json"))
        bili_cookies = bili.verify_cookie()
        
        def _check_bili():
            sess = requests.Session()
            sess.cookies.set("SESSDATA", bili_cookies["SESSDATA"])
            sess.cookies.set("bili_jct", bili_cookies["bili_jct"])
            sess.cookies.set("buvid3", bili_cookies["buvid3"])
            sess.headers["User-Agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
            sess.headers["Referer"] = "https://member.bilibili.com/platform/upload/video/frame"
            sess.headers["Origin"] = "https://member.bilibili.com"
            r = sess.get("https://member.bilibili.com/x/vupre/web/archive/pre",
                         params={"lang": "cn"}, timeout=10)
            return r.json()
        
        pre_data = _check_bili()
        if pre_data.get("code") != 0 and pre_data.get("code") == -101:
            # cookie 失效，尝试自动刷新
            print("[bili] cookie 失效，尝试自动刷新...")
            if ensure_bili_cookies(force=True):
                # 刷新成功，重新加载
                bili = AccountUtil(config_path=join_root_path("config/_bili_cookie.json"))
                bili_cookies = bili.verify_cookie()
                pre_data = _check_bili()
        
        if pre_data.get("code") == 0:
            print(f"B 站 cookie 有效，用户: {bili_cookies.get('user_name', 'unknown')}")
        else:
            print(f"[WARN] B 站 cookie 预检失败: code={pre_data.get('code')} "
                  f"{pre_data.get('message')}，上传时可能 403", file=sys.stderr)
    except Exception as e:
        print(f"[WARN] B 站 cookie 预检失败（不影响启动）: {e}", file=sys.stderr)

    current_dir = os.path.dirname(os.path.abspath(__file__))
    app = Flask(
        __name__,
        template_folder=f'{current_dir}/templates',
        static_folder=f'{current_dir}/../static',
        static_url_path='/static'
    )
    app.config['SECRET_KEY'] = secrets.token_urlsafe(32)
    app.config['SESSION_TYPE'] = 'filesystem'

    @app.template_filter('static_path')
    def static_path_filter(path):
        return re.sub(r'^.*[\\/]static[\\/]', '/static/', path.replace('\\', '/'))

    app.jinja_env.filters['static_path'] = static_path_filter

    @app.context_processor
    def inject_global_vars():
        return {
            'need_add_button': request.path != '/' and request.path != '/download',
        }

    @app.before_request
    def setup_session():
        session.permanent = True

    def login_required(view):
        @wraps(view)
        def wrapped_view(*args, **kwargs):
            if 'login_name' in session:
                print(session['login_name'], '已登录', request.headers.get('User-Agent'))
                return view(*args, **kwargs)
            flash('请先登录', 'danger')
            return redirect(url_for('login'))
        return wrapped_view

    @app.route('/', methods=['GET', 'POST'])
    def login():
        return login_controller(session)

    @app.route('/download', methods=['GET', 'POST'])
    @login_required
    def download():
        url = request.args.get('url', default=None, type=str)
        return download_controller(session, url)

    @app.route('/delete/<video_id>', methods=['GET'])
    def delete(video_id):
        return delete_controller(session, video_id)

    @app.route('/fetch_pending_list', methods=['GET'])
    def fetch_pending():
        return fetch_pending_list()

    @app.route('/upload', methods=['POST'])
    async def upload():
        return await upload_controller(session)

    @app.route('/list', methods=['GET'])
    @login_required
    def list_page():
        return list_controller(session)

    @app.route('/api/download/progress/<video_id>', methods=['GET'])
    def get_download_progress(video_id):
        progress = download_progress.get_progress(video_id)
        if progress:
            return jsonify(progress)
        return '', 404

    @app.route('/api/download/progress', methods=['GET'])
    def get_all_download_progress():
        all_progress = download_progress.get_all_progress()
        return jsonify(list(all_progress.values()))

    @app.route('/api/pending_terms/<video_id>', methods=['GET'])
    def get_pending_terms(video_id):
        from utils.term_manager import get_term_manager
        term_manager = get_term_manager()
        terms = term_manager.get_pending_terms(video_id)
        if terms:
            return jsonify({'terms': terms})
        return '', 404

    @app.route('/api/confirm_terms/<video_id>', methods=['POST'])
    def confirm_terms(video_id):
        from utils.term_manager import get_term_manager
        term_manager = get_term_manager()
        data = request.get_json()
        accepted_terms = data.get('accepted_terms', {})
        term_manager.confirm_terms(video_id, accepted_terms)
        return jsonify({'status': 'ok'})

    return app
