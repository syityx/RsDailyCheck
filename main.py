import os
import time
import re
import logging
import hashlib
from datetime import datetime
from typing import Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import ddddocr
import configparser
from logging.handlers import RotatingFileHandler

# 日志配置
logging.basicConfig(
    level=os.getenv("RS_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


class Discuz:
    def __init__(self, base_url: str, username: str, password: str, save_captcha: bool = False):
        """
        初始化 Discuz 签到类

        Args:
            base_url (str): 站点基础地址（如 https://rs.xidian.edu.cn）
            username (str): 用户名
            password (str): 密码（将以 MD5 形式提交）
            save_captcha (bool): 识别前是否保存验证码图片到本地
        """
        self.base_url = base_url.rstrip('/')
        self.session = requests.Session()
        self.url_checkin = f"{self.base_url}/plugin.php?id=dsu_paulsign:sign"
        self.url_login = f"{self.base_url}/member.php?mod=logging&action=login"
        self.username = username
        self.password = password
        self.ocr = ddddocr.DdddOcr()
        self.timeout = (5, 10)  # (连接超时, 读取超时)
        self.save_captcha = save_captcha or os.getenv("RS_SAVE_CAPTCHA") == "1"
        self.cookie_file = os.getenv("RS_COOKIE_FILE", "cookie.txt")
        self.cookie_loaded = False

        # 统一设置会话头
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Content-Type': 'application/x-www-form-urlencoded',
            'Referer': f"{self.base_url}/plugin.php?id=dsu_paulsign:sign",
        })

        # 配置重试策略
        retries = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=frozenset(['GET', 'POST'])
        )
        adapter = HTTPAdapter(max_retries=retries)
        self.session.mount('http://', adapter)
        self.session.mount('https://', adapter)

        # 优先从 cookie.txt 加载会话（若存在）
        self._load_cookie_file()

    def _load_cookie_file(self) -> None:
        if os.path.exists(self.cookie_file):
            try:
                with open(self.cookie_file, 'r', encoding='utf-8') as f:
                    cookie_string = f.read()
                cookies_dic = self.parse_cookie_string(cookie_string)
                if cookies_dic:
                    self.session.cookies.update(cookies_dic)
                    self.cookie_loaded = True
                    logger.info("已从 cookie 文件加载会话。")
            except Exception as e:
                logger.warning(f"加载 cookie 文件失败: {e}")

    def _is_logged_in(self) -> bool:
        try:
            response = self.session.get(self.url_checkin, timeout=self.timeout)
            txt = response.text or ''
            if '退出' in txt or '欢迎您回来' in txt:
                return True
            if '登录' in txt or 'login' in txt:
                return False
            return False
        except Exception as e:
            logger.warning(f"检测登录状态失败: {e}")
            return False

    def login(self, max_retries: int = 5) -> bool:
        """
        登录站点，自动识别验证码并重试
        """
        # 优先使用 cookie.txt 登录
        if self._is_logged_in():
            logger.info("已通过 cookie 登录，无需密码登录。")
            return True
        if self.cookie_loaded:
            logger.info("cookie 已加载但不可用或过期，改用密码登录。")
        else:
            logger.info("未找到 cookie 或未加载，使用密码登录。")

        for attempt in range(max_retries):
            try:
                # 密码 MD5
                m = hashlib.md5()
                m.update(self.password.encode('utf-8'))
                pwd_md5 = m.hexdigest()

                login_formhash = self.get_formhash(self.url_login)

                if not login_formhash:
                    logger.warning("登录页面未获取到 formhash，可能不需要或页面结构变化。")

                seccodehash, captcha = self.get_captcha()
            
                if not seccodehash or not captcha:
                    raise RuntimeError("验证码或 seccodehash 获取失败")

                login_data = {
                    'formhash': login_formhash or '',
                    'referer': f"{self.base_url}/./",
                    'username': self.username,
                    'password': pwd_md5,
                    'questionid': '0',
                    'answer': '',
                    'seccodehash': seccodehash,
                    'seccodemodid': 'member::logging',
                    'seccodeverify': captcha,
                }
                
                headers = {
                    'User-Agent': self.session.headers.get('User-Agent', ''),
                    'Referer': self.url_login,
                    'Content-Type': 'application/x-www-form-urlencoded',
                }
                url_login_ = f'{self.base_url}/member.php?mod=logging&action=login&loginsubmit=yes&loginhash=Lm9sD&inajax=1'
                response = self.session.post(url_login_, data=login_data, headers=headers, timeout=self.timeout)
                txt = response.text or ''

                if '验证码填写错误' in txt:
                    logger.info(f'第{attempt + 1}次尝试：验证码填写错误，重新获取验证码...')
                    time.sleep(min(2.0, 0.5 * (2 ** attempt)))
                    continue

                if '欢迎您回来' in txt:
                    username_pattern = r'欢迎您回来，([^，]+ [^，]+)，现在将转入登录前页面'
                    username_match = re.search(username_pattern, txt)
                    if username_match:
                        logger.info(f'登录成功，{username_match.group(1)}')
                    else:
                        logger.info('登录成功')

                    # 密码登录成功后保存 cookie
                    try:
                        cookies_string = '; '.join([f"{k}={v}" for k, v in self.session.cookies.get_dict().items()])
                        with open(self.cookie_file, 'w', encoding='utf-8') as file:
                            file.write(cookies_string)
                        logger.info('已保存 cookie 到文件。')
                    except Exception as e:
                        logger.warning(f'保存 cookie 失败: {e}')
                    return True

                logger.warning("登录失败：服务器返回内容未匹配成功。")

            except Exception as e:
                logger.error(f"第{attempt + 1}次尝试出错: {e}")
                time.sleep(min(2.0, 0.5 * (2 ** attempt)))
                continue

        return False

    def get_captcha(self):
        """
        获取验证码图片并识别

        Returns:
            tuple: (seccodehash, captcha_text)
        """
        try:
            login_page_url = self.url_login
            response = self.session.get(login_page_url, timeout=self.timeout)
            page_text = response.text or ''

            # 提取 seccodehash
            seccodehash_match = re.search(r'seccode_([a-zA-Z0-9]+)', page_text)
            if not seccodehash_match:
                logger.warning("未在登录页找到 seccodehash")
                return None, None
            seccodehash = seccodehash_match.group(1)

            captcha_url = f"{self.base_url}/misc.php?mod=seccode&update={seccodehash}"
            headers = {
                'User-Agent': self.session.headers.get('User-Agent', ''),
                'Referer': login_page_url,
            }
            captcha_response = self.session.get(captcha_url, headers=headers, timeout=self.timeout)
            img_bytes = captcha_response.content

            # 可选保存验证码图片
            if self.save_captcha:
                try:
                    with open('captcha.png', 'wb') as f:
                        f.write(img_bytes)
                except Exception as e:
                    logger.warning(f"保存验证码图片失败: {e}")

            # 使用 ddddocr 识别验证码
            captcha_text = self.ocr.classification(img_bytes)
            logger.debug(f"识别到的验证码为: {captcha_text}")
            return seccodehash, captcha_text

        except Exception as e:
            logger.error(f"获取验证码时出错: {e}")
            return None, None

    def get_formhash(self, page: Optional[str] = None) -> Optional[str]:
        """
        从页面获取 formhash

        Args:
            page (str | None): 目标页面，默认使用签到页

        Returns:
            str | None: formhash 值，失败返回 None
        """
        try:
            checkin_page_url = page or self.url_checkin
            response = self.session.get(checkin_page_url, timeout=self.timeout)
            formhash_match = re.search(r'name="formhash" value="([a-zA-Z0-9]+)"', response.text or '')
            if formhash_match:
                return formhash_match.group(1)
            logger.warning("未能在页面中提取 formhash")
            return None
        except Exception as e:
            logger.error(f"获取formhash时出错: {e}")
            return None

    def perform_checkin(self, message: str = "每日签到", qdmode: str = '1', qdxq: str = 'kx', cookies: Optional[
        dict] = None) -> dict:
        """
        执行签到操作

        Args:
            message (str): 签到留言
            qdmode (str): 签到模式（默认 '1'）
            qdxq (str): 心情（默认 'kx'）
            cookies (dict | None): 额外的 cookies（可选）

        Returns:
            dict: 签到结果
        """
        if cookies:
            self.session.cookies.update(cookies)

        # 获取 formhash
        formhash = self.get_formhash(self.url_checkin)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not formhash:
            return {
                "success": False,
                "message": "无法获取formhash，请检查签到插件是否启用",
                "timestamp": ts,
            }

        # 构造签到数据
        checkin_data = {
            'formhash': formhash,
            'qdmode': qdmode,
            'qdxq': qdxq,
            'todaysay': message,
            'fastreply': '1'
        }

        headers = {
            'User-Agent': self.session.headers.get('User-Agent', ''),
            'Referer': f"{self.base_url}/plugin.php?id=dsu_paulsign:sign",
            'Content-Type': 'application/x-www-form-urlencoded',
        }

        try:
            # 提交签到请求
            checkin_url = f"{self.base_url}/plugin.php?id=dsu_paulsign:sign&operation=qiandao&infloat=1&inajax=1"
            response = self.session.post(checkin_url, data=checkin_data, headers=headers, timeout=self.timeout)
            txt = response.text or ''

            # 解析签到结果
            if '签到成功' in txt or '恭喜您签到成功' in txt:
                return {
                    "success": True,
                    "message": "签到成功",
                    "timestamp": ts,
                }
            elif '您今日已经签到' in txt:
                return {
                    "success": True,
                    "message": "今日已签到，无需重复签到",
                    "timestamp": ts,
                }
            else:
                return {
                    "success": False,
                    "message": "签到失败，可能已签到或插件未启用",
                    "timestamp": ts,
                    "response_snippet": txt[:200],
                }

        except Exception as e:
            return {
                "success": False,
                "message": f"签到请求异常: {str(e)}",
                "timestamp": ts,
            }

    @staticmethod
    def parse_cookie_string(cookie_str: str) -> dict:
        """
        将形如 "key1=value1; key2=value2;" 的字符串解析为字典

        Args:
            cookie_str (str): 包含键值对的字符串

        Returns:
            dict: 解析后的键值对字典
        """
        result = {}
        pairs = cookie_str.split(';')
        for pair in pairs:
            pair = pair.strip()
            if pair and '=' in pair:
                key, value = pair.split('=', 1)
                result[key.strip()] = value.strip()
        return result


# 在类定义之后，增加读取配置文件的工具函数
def load_config(config_path: Optional[str] = None) -> dict:
    path = config_path or os.path.join(os.path.dirname(__file__), 'config.ini')
    cfg: dict[str, str] = {}
    if os.path.exists(path):
        parser = configparser.ConfigParser()
        try:
            parser.read(path, encoding='utf-8')
            section = 'rs'
            if section in parser:
                for key, value in parser[section].items():
                    cfg[key.upper()] = value
        except Exception as e:
            logger.warning(f'读取配置文件失败: {e}')
    return cfg


if __name__ == "__main__":
    # 先读取配置文件（可通过 RS_CONFIG_FILE 指定路径），配置文件值优先于环境变量
    cfg = load_config(os.getenv('RS_CONFIG_FILE'))

    # 将与可选行为相关的配置同步到进程环境，复用现有逻辑
    for k in ('RS_COOKIE_FILE', 'RS_SAVE_CAPTCHA'):
        if cfg.get(k) is not None:
            os.environ[k] = cfg[k]

    base_url = (cfg.get('RS_BASE_URL') or os.getenv('RS_BASE_URL') or 'https://rs.xidian.edu.cn')
    username = (cfg.get('RS_USERNAME') or os.getenv('RS_USERNAME'))
    password = (cfg.get('RS_PASSWORD') or os.getenv('RS_PASSWORD'))
    message = (cfg.get('RS_MESSAGE') or os.getenv('RS_MESSAGE') or '每日签到')
    qdmode = (cfg.get('RS_QDMODE') or os.getenv('RS_QDMODE') or '1')
    qdxq = (cfg.get('RS_QDXQ') or os.getenv('RS_QDXQ') or 'kx')

    # 允许通过配置文件调整日志级别
    log_level = (cfg.get('RS_LOG_LEVEL') or os.getenv('RS_LOG_LEVEL') or 'INFO')
    logger.setLevel(log_level)

    # 如配置了日志文件，则写入文件并使用滚动策略
    log_file = (cfg.get('RS_LOG_FILE') or os.getenv('RS_LOG_FILE'))
    if log_file:
        try:
            log_dir = os.path.dirname(log_file)
            if log_dir:
                os.makedirs(log_dir, exist_ok=True)
            max_bytes = int(cfg.get('RS_LOG_MAX_BYTES') or os.getenv('RS_LOG_MAX_BYTES') or 1048576)
            backup_count = int(cfg.get('RS_LOG_BACKUP_COUNT') or os.getenv('RS_LOG_BACKUP_COUNT') or 3)
            encoding = (cfg.get('RS_LOG_ENCODING') or os.getenv('RS_LOG_ENCODING') or 'utf-8')
            file_handler = RotatingFileHandler(log_file, maxBytes=max_bytes, backupCount=backup_count, encoding=encoding)
            file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            file_handler.setLevel(log_level)
            logger.addHandler(file_handler)
            # logger.info(f"日志将写入 {log_file}")
        except Exception as e:
            logger.warning(f"日志文件配置失败: {e}")

    if not username or not password:
        logger.error('请通过配置文件或环境变量提供 RS_USERNAME 和 RS_PASSWORD')
        raise SystemExit(1)

    checkin = Discuz(base_url, username, password)
    if not checkin.login():
        logger.error('登录失败')
        raise SystemExit(1)

    result = checkin.perform_checkin(message=message, qdmode=qdmode, qdxq=qdxq)
    # print(result.get('message', '未知结果'))
    logger.info(result.get('message', '未知结果'))
