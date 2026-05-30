#!/usr/bin/env python3
"""
Twikit HTTP Server - 可部署版本
支持局域网访问的 Twitter/X API 服务
"""

import asyncio
import json
import os
import sys
import re
import urllib.parse

# 修复 Windows 编码问题
if os.name == 'nt':
    sys.stdin.reconfigure(encoding='utf-8')
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse, urljoin
from twikit import Client
from twikit.errors import TweetNotAvailable

# HTTP 服务器
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
import threading
import concurrent.futures
import time

# 用于反向代理
import httpx

# 获取脚本所在目录
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
COOKIES_PATH = os.path.join(SCRIPT_DIR, 'cookies.json')

class TwikitService:
    """Twikit 服务类"""
    
    def __init__(self):
        self.client = Client('en-US')
        self._initialized = False
        self.proxy_http = None
    async def initialize(self):
        """初始化客户端"""
        try:
            if os.path.exists(COOKIES_PATH):
                self.client.load_cookies(COOKIES_PATH)
                self._initialized = True
                print(f"[OK] 已加载 cookies: {COOKIES_PATH}")
                return True
            else:
                print(f"[WARN] Cookies 文件不存在: {COOKIES_PATH}")
                return False
        except Exception as e:
            print(f"[ERROR] 初始化失败: {e}")
            return False
    
    async def _get_proxy_http(self):
        if self.proxy_http is None:
            self.proxy_http = httpx.AsyncClient(
                headers={
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                    'Accept-Language': 'en-US,en;q=0.9',
                },
                follow_redirects=False
            )
            # 先访问首页获取初始 cookies（guest_token 等）
            await self.proxy_http.get('https://x.com/')
        return self.proxy_http

    async def proxy_to_x(self, method: str, path: str, headers: dict, body: bytes = None) -> Dict:
        """反向代理请求到 x.com，自动捕获 cookies"""
        x_url = f'https://x.com{path}'
        proxy_http = await self._get_proxy_http()

        proxy_headers = {}
        for k, v in headers.items():
            kl = k.lower()
            if kl not in ('host', 'accept-encoding', 'connection', 'content-length', 'cookie'):
                proxy_headers[k] = v
        # 重写 Referer
        referer = headers.get('Referer', '')
        if '/x/' in referer:
            proxy_headers['Referer'] = re.sub(r'https?://[^/]+/x/', 'https://x.com/', referer)

        try:
            if method == 'GET':
                resp = await proxy_http.request('GET', x_url, headers=proxy_headers)
            else:
                resp = await proxy_http.request(method, x_url, content=body, headers=proxy_headers)

            # cookies 自动由 proxy_http 持久化管理
            # 检测 auth_token → 登录成功
            for name, value in proxy_http.cookies.items():
                if name == 'auth_token' and value:
                    for k, v in proxy_http.cookies.items():
                        self.client.http.cookies[k] = v
                    self.client.save_cookies(COOKIES_PATH)
                    print(f"[AUTH] 登录成功！auth_token={value[:20]}... cookies 已保存到 {COOKIES_PATH}")
                    break

            # 重写响应
            out_headers = dict(resp.headers)
            if 'location' in out_headers:
                loc = out_headers['location']
                loc = re.sub(r'https://(twitter|x)\.com/', '/x/', loc)
                loc = re.sub(r'//(twitter|x)\.com/', '/x/', loc)
                out_headers['location'] = loc

            out_body = resp.content
            ct = out_headers.get('content-type', '')
            if 'text/html' in ct:
                text = resp.text
                text = re.sub(r'(href|src|action)=["\']https?://(twitter|x)\.com/', r'\1="/x/', text)
                text = re.sub(r'(href|src|action)=["\']//(twitter|x)\.com/', r'\1="/x/', text)
                text = re.sub(r'(href|src|action)=["\']/(?![/xapi]|x/|api/)', r'\1="/x/', text)
                out_body = text.encode('utf-8')
                out_headers['content-length'] = str(len(out_body))

            return {
                'status': resp.status_code,
                'headers': out_headers,
                'body': out_body,
                'cookies': dict(proxy_http.cookies)
            }
        except Exception as e:
            print(f"[PROXY ERROR] {method} {path}: {type(e).__name__}: {e}")
            return {'status': 502, 'headers': {'content-type': 'text/plain'}, 'body': str(e).encode('utf-8'), 'cookies': {}}

    async def login(self, auth_info_1: str, password: str, auth_info_2: str = None, totp_secret: str = None) -> Dict:
        """使用账号密码登录并保存 cookies"""
        try:
            self.client = Client('en-US')
            await self.client.login(
                auth_info_1=auth_info_1,
                auth_info_2=auth_info_2,
                password=password,
                totp_secret=totp_secret,
                cookies_file=COOKIES_PATH
            )
            self._initialized = True
            return {"success": True, "message": "登录成功，cookies 已保存"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def set_cookies(self, cookies: dict) -> Dict:
        """直接设置 cookies（从浏览器导出后传入）"""
        try:
            self.client = Client('en-US')
            self.client.set_cookies(cookies, clear_cookies=True)
            self.client.save_cookies(COOKIES_PATH)
            self._initialized = True
            return {"success": True, "message": f"cookies 已保存（{len(cookies)} 项）", "cookie_count": len(cookies)}
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def search_tweets(self, query: str, search_type: str = "Latest", count: int = 20) -> Dict:
        """搜索推文"""
        try:
            tweets = await self.client.search_tweet(query, product=search_type)
            
            results = []
            for i, tweet in enumerate(tweets[:count], 1):
                results.append({
                    "index": i,
                    "id": tweet.id,
                    "author": tweet.user.name,
                    "username": tweet.user.screen_name,
                    "created_at": tweet.created_at,
                    "text": tweet.text,
                    "likes": tweet.favorite_count,
                    "retweets": tweet.retweet_count,
                    "replies": tweet.reply_count,
                    "media_count": len(tweet.media) if tweet.media else 0
                })
            
            return {
                "success": True,
                "query": query,
                "search_type": search_type,
                "count": len(results),
                "tweets": results
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    async def get_user_info(self, username: str) -> Dict:
        """获取用户信息"""
        try:
            user = await self.client.get_user_by_screen_name(username)
            return {
                "success": True,
                "id": user.id,
                "name": user.name,
                "username": user.screen_name,
                "description": user.description,
                "followers": user.followers_count,
                "following": user.following_count,
                "tweets_count": user.statuses_count,
                "verified": user.verified,
                "created_at": user.created_at
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    async def get_user_tweets(self, username: str, count: int = 20) -> Dict:
        """获取用户推文"""
        try:
            user = await self.client.get_user_by_screen_name(username)
            tweets = await user.get_tweets('Tweets')
            
            results = []
            for i, tweet in enumerate(tweets[:count], 1):
                results.append({
                    "index": i,
                    "id": tweet.id,
                    "created_at": tweet.created_at,
                    "text": tweet.text,
                    "likes": tweet.favorite_count,
                    "retweets": tweet.retweet_count,
                    "replies": tweet.reply_count,
                    "media_count": len(tweet.media) if tweet.media else 0
                })
            
            return {
                "success": True,
                "username": username,
                "count": len(results),
                "tweets": results
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    async def get_trends(self) -> Dict:
        """获取热门趋势"""
        try:
            trends = await self.client.get_trends('trending')
            
            results = []
            for i, trend in enumerate(trends[:20], 1):
                results.append({
                    "index": i,
                    "name": trend.name,
                    "tweet_count": trend.tweets_count if trend.tweets_count else "N/A"
                })
            
            return {
                "success": True,
                "count": len(results),
                "trends": results
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    async def download_tweet_media(self, tweet_id: str, output_dir: str = "./downloads") -> Dict:
        """下载推文媒体"""
        try:
            os.makedirs(output_dir, exist_ok=True)

            # tweet_detail 的返回结构经常变动，容易解析失败。
            # 这里优先走 get_tweet_by_id（信息更全），失败则回退到
            # tweet_results_by_rest_ids（结构更稳定）。
            try:
                tweet = await self.client.get_tweet_by_id(tweet_id)
            except TweetNotAvailable:
                tweets = await self.client.get_tweets_by_ids([tweet_id])
                tweet = tweets[0] if tweets else None

            if tweet is None:
                return {"success": False, "error": "无法获取该推文（可能不存在/权限受限/结构变动）"}
            
            if not tweet.media:
                return {"success": False, "error": "该推文没有媒体文件"}
            
            downloaded_files = []
            
            for i, media in enumerate(tweet.media):
                if media.type == 'photo':
                    ext = 'jpg'
                    output_path = os.path.join(output_dir, f"tweet_{tweet_id}_media_{i}.{ext}")
                    await media.download(output_path)
                    downloaded_files.append({"type": "photo", "path": output_path})
                    
                elif media.type == 'animated_gif':
                    ext = 'mp4'
                    output_path = os.path.join(output_dir, f"tweet_{tweet_id}_media_{i}.{ext}")
                    await media.streams[-1].download(output_path)
                    downloaded_files.append({"type": "gif", "path": output_path})
                    
                elif media.type == 'video':
                    ext = 'mp4'
                    output_path = os.path.join(output_dir, f"tweet_{tweet_id}_media_{i}.{ext}")
                    best_stream = max(media.streams, key=lambda s: s.bitrate or 0)
                    await best_stream.download(output_path)
                    downloaded_files.append({"type": "video", "path": output_path, "bitrate": best_stream.bitrate})
            
            return {
                "success": True,
                "tweet_id": tweet_id,
                "tweet_url": f"https://x.com/{tweet.user.screen_name}/status/{tweet_id}",
                "author": tweet.user.name,
                "username": tweet.user.screen_name,
                "media_count": len(downloaded_files),
                "downloaded_files": downloaded_files,
                "output_dir": os.path.abspath(output_dir)
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    async def search_user(self, query: str, count: int = 20) -> Dict:
        """搜索用户"""
        try:
            result = await self.client.search_user(query, count=count)
            users = []
            for i, user in enumerate(result[:count], 1):
                users.append({
                    "index": i,
                    "id": user.id,
                    "name": user.name,
                    "username": user.screen_name,
                    "description": user.description,
                    "followers": user.followers_count,
                    "following": user.following_count,
                    "tweets_count": user.statuses_count,
                    "verified": user.verified,
                    "is_blue_verified": user.is_blue_verified,
                    "profile_image_url": user.profile_image_url
                })
            return {
                "success": True,
                "query": query,
                "count": len(users),
                "users": users
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def download_user_media(self, username: str, count: int = 20, output_dir: str = "./downloads") -> Dict:
        """下载用户媒体"""
        try:
            user = await self.client.get_user_by_screen_name(username)
            tweets = await user.get_tweets('Tweets')
            
            user_output_dir = os.path.join(output_dir, username)
            os.makedirs(user_output_dir, exist_ok=True)
            
            media_tweets = [t for t in tweets if t.media]
            total_downloaded = 0
            
            for tweet in media_tweets[:count]:
                for i, media in enumerate(tweet.media):
                    try:
                        if media.type == 'photo':
                            ext = 'jpg'
                            output_path = os.path.join(user_output_dir, f"{username}_tweet_{tweet.id}_media_{i}.{ext}")
                            await media.download(output_path)
                            total_downloaded += 1
                        elif media.type == 'animated_gif':
                            ext = 'mp4'
                            output_path = os.path.join(user_output_dir, f"{username}_tweet_{tweet.id}_media_{i}.{ext}")
                            await media.streams[-1].download(output_path)
                            total_downloaded += 1
                        elif media.type == 'video':
                            ext = 'mp4'
                            output_path = os.path.join(user_output_dir, f"{username}_tweet_{tweet.id}_media_{i}.{ext}")
                            best_stream = max(media.streams, key=lambda s: s.bitrate or 0)
                            await best_stream.download(output_path)
                            total_downloaded += 1
                    except Exception as e:
                        print(f"下载失败: {e}")
            
            return {
                "success": True,
                "username": username,
                "user_name": user.name,
                "tweets_checked": len(tweets),
                "tweets_with_media": len(media_tweets),
                "total_downloaded": total_downloaded,
                "output_dir": os.path.abspath(user_output_dir)
            }
        except Exception as e:
            return {"success": False, "error": str(e)}


# 全局服务实例
twikit_service = TwikitService()


class AsyncExecutor:
    """在后台线程中常驻一个 asyncio event loop，用于执行所有 async 任务。

    解决 BaseHTTPRequestHandler(多线程/同步) + asyncio.run(反复创建/关闭 loop)
    导致的 'Event loop is closed' 问题。
    """

    def __init__(self):
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return

        def _runner():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_forever()

        self._thread = threading.Thread(target=_runner, name="twikit-async-loop", daemon=True)
        self._thread.start()

        # 等待 loop 就绪
        while self._loop is None:
            pass

    def run(self, coro):
        if self._loop is None:
            raise RuntimeError("AsyncExecutor loop not started")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result()


# 全局异步执行器（单一常驻 loop）
async_executor = AsyncExecutor()


class RequestHandler(BaseHTTPRequestHandler):
    """HTTP 请求处理器"""

    def log_message(self, format, *args):
        """自定义日志"""
        try:
            msg = format % args
        except Exception:
            msg = str(format)
        print(f"[{self.log_date_time_string()}] {msg}")
    
    def send_json_response(self, data: Dict, status_code: int = 200):
        """发送 JSON 响应"""
        self.send_response(status_code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))
    
    def do_OPTIONS(self):
        """处理 CORS 预检请求"""
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()
    
    def do_GET(self):
        """处理 GET 请求"""
        t0 = time.time()
        parsed_path = urlparse(self.path)
        path = parsed_path.path
        query_params = parse_qs(parsed_path.query)

        # 反向代理 /x/* → x.com （用于登录等浏览器交互）
        if path.startswith('/x/'):
            self._proxy_request('GET', path[2:], dict(self.headers))
            return

        # API 路由
        if path == '/api/search':
            # Accept both `q` and `query` for compatibility
            query = query_params.get('q', [''])[0] or query_params.get('query', [''])[0]
            search_type = query_params.get('type', ['Latest'])[0]
            count = int(query_params.get('count', ['20'])[0])
            
            result = async_executor.run(twikit_service.search_tweets(query, search_type, count))
            self.send_json_response(result)
            
        elif path == '/api/search/user':
            query = query_params.get('q', [''])[0] or query_params.get('query', [''])[0]
            count = int(query_params.get('count', ['20'])[0])
            result = async_executor.run(twikit_service.search_user(query, count))
            self.send_json_response(result)
            
        elif path == '/api/user/info':
            username = query_params.get('username', [''])[0]
            result = async_executor.run(twikit_service.get_user_info(username))
            self.send_json_response(result)
            
        elif path == '/api/user/tweets':
            username = query_params.get('username', [''])[0]
            count = int(query_params.get('count', ['20'])[0])
            result = async_executor.run(twikit_service.get_user_tweets(username, count))
            self.send_json_response(result)
            
        elif path == '/api/trends':
            result = async_executor.run(twikit_service.get_trends())
            self.send_json_response(result)
            
        elif path == '/api/download/tweet':
            tweet_id = query_params.get('tweet_id', [''])[0]
            output_dir = query_params.get('output_dir', ['./downloads'])[0]
            result = async_executor.run(twikit_service.download_tweet_media(tweet_id, output_dir))
            self.send_json_response(result)
            
        elif path == '/api/download/user':
            username = query_params.get('username', [''])[0]
            count = int(query_params.get('count', ['20'])[0])
            output_dir = query_params.get('output_dir', ['./downloads'])[0]
            result = async_executor.run(twikit_service.download_user_media(username, count, output_dir))
            self.send_json_response(result)
            

        elif path == '/':
            # 首页 - API 文档
            api_doc = {
                "name": "Twikit HTTP Server",
                "version": "1.0.0",
                "description": "Twitter/X API HTTP 服务",
                "logged_in": os.path.exists(COOKIES_PATH),
                "endpoints": {
                    "GET /api/search?q=关键词&type=Latest&count=20": "搜索推文",
                    "GET /api/search/user?q=关键词&count=20": "搜索用户",
                    "GET /api/user/info?username=用户名": "获取用户信息",
                    "GET /api/user/tweets?username=用户名&count=20": "获取用户推文",
                    "GET /api/trends": "获取热门趋势",
                    "GET /api/download/tweet?tweet_id=ID&output_dir=./downloads": "下载推文媒体",
                    "GET /api/download/user?username=用户名&count=20&output_dir=./downloads": "下载用户媒体",

                }
            }
            self.send_json_response(api_doc)
            
        else:
            self.send_json_response({"error": "Not Found"}, 404)

        dt = (time.time() - t0) * 1000
        print(f"[PERF] GET {path} took {dt:.0f}ms")
    
    def _proxy_request(self, method: str, path: str, headers: dict, body: bytes = None):
        """反向代理到 x.com"""
        result = async_executor.run(twikit_service.proxy_to_x(method, path, headers, body))
        self.send_response(result['status'])
        excluded = {'content-encoding', 'transfer-encoding', 'connection'}
        for k, v in result['headers'].items():
            if k.lower() not in excluded:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(result['body'])

    def do_POST(self):
        """处理 POST 请求"""
        parsed_path = urlparse(self.path)
        path = parsed_path.path

        # 反向代理 /x/* → x.com
        if path.startswith('/x/'):
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            self._proxy_request('POST', path[2:], dict(self.headers), body)
            return
        
        # 读取请求体（仅用于 API）
        content_length = int(self.headers.get('Content-Length', 0))
        post_data = self.rfile.read(content_length).decode('utf-8')
        
        try:
            body_json = json.loads(post_data) if post_data else {}
        except json.JSONDecodeError:
            self.send_json_response({"error": "Invalid JSON"}, 400)
            return
        
        if path == '/api/search':
            query = body_json.get('query', '')
            search_type = body_json.get('search_type', 'Latest')
            count = body_json.get('count', 20)
            result = async_executor.run(twikit_service.search_tweets(query, search_type, count))
            self.send_json_response(result)
            
        elif path == '/api/search/user':
            query = body_json.get('query', '')
            count = body_json.get('count', 20)
            result = async_executor.run(twikit_service.search_user(query, count))
            self.send_json_response(result)
            
        elif path == '/api/user/info':
            username = body_json.get('username', '')
            result = async_executor.run(twikit_service.get_user_info(username))
            self.send_json_response(result)
            
        elif path == '/api/user/tweets':
            username = body_json.get('username', '')
            count = body_json.get('count', 20)
            result = async_executor.run(twikit_service.get_user_tweets(username, count))
            self.send_json_response(result)
            
        elif path == '/api/download/tweet':
            tweet_id = body_json.get('tweet_id', '')
            output_dir = body_json.get('output_dir', './downloads')
            result = async_executor.run(twikit_service.download_tweet_media(tweet_id, output_dir))
            self.send_json_response(result)
            
        elif path == '/api/download/user':
            username = body_json.get('username', '')
            count = body_json.get('count', 20)
            output_dir = body_json.get('output_dir', './downloads')
            result = async_executor.run(twikit_service.download_user_media(username, count, output_dir))
            self.send_json_response(result)
            
        else:
            self.send_json_response({"error": "Not Found"}, 404)


def get_local_ip():
    """获取本机 IP 地址"""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except:
        return "127.0.0.1"


def run_server(host='0.0.0.0', port=8000):
    """运行 HTTP 服务器"""
    # 初始化服务
    print("=" * 80)
    print("Twikit HTTP Server - 启动中")
    print("=" * 80)
    
    # 启动常驻 event loop（供所有请求复用）
    async_executor.start()

    try:
        success = async_executor.run(twikit_service.initialize())
    except Exception as e:
        print(f"[WARN] Initialization error: {e}")
        success = False
    if not success:
        print("[WARN] 未找到 cookies，将启动无认证模式（可通过 /x/login 登录获取 cookies）")

    # 预初始化代理会话（获取 x.com 的 guest_token）
    try:
        result = async_executor.run(asyncio.wait_for(twikit_service._get_proxy_http(), timeout=8))
        print("[OK] 代理会话已初始化")
    except asyncio.TimeoutError:
        print("[WARN] 代理会话初始化超时，不影响服务器启动")
    except Exception as e:
        print(f"[WARN] 代理会话初始化失败: {e}")

    # 启动 HTTP 服务器
    ThreadingTCPServer.allow_reuse_address = True
    ThreadingTCPServer.daemon_threads = True
    with ThreadingTCPServer((host, port), RequestHandler) as httpd:
        local_ip = get_local_ip()
        print("\n[OK] 服务器已启动!")
        print("\n[INFO] 访问地址:")
        print(f"   本机: http://127.0.0.1:{port}")
        print(f"   局域网: http://{local_ip}:{port}")
        print(f"\n[INFO] API 文档: http://{local_ip}:{port}/")
        print("\n[INFO] 按 Ctrl+C 停止服务器")
        print("=" * 80)
        
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n\n[OK] 服务器已停止")


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description='Twikit HTTP Server')
    parser.add_argument('--host', default='0.0.0.0', help='主机地址 (默认: 0.0.0.0)')
    parser.add_argument('--port', type=int, default=8000, help='端口号 (默认: 8000)')
    
    args = parser.parse_args()
    
    run_server(args.host, args.port)
