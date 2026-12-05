#!/usr/bin/env python3
"""atf：把仓库里的站点内容（首页、Logo 等）推送到 NewAPI 后台。只用标准库。

用法（在仓库根目录运行）：
  python3 scripts/atf.py check             检查管理员令牌，显示线上版本和各设置项
  python3 scripts/atf.py preview [页面]    本地实时预览（页面：home / about / agreement / privacy，默认 home）
  python3 scripts/atf.py diff              对比本地文件和线上设置
  python3 scripts/atf.py push [设置项] [--yes]  推送有变化的设置项（可只推指定项，如 push About；推送前自动快照）
  python3 scripts/atf.py restore <快照目录> 用快照恢复线上设置

配置：仓库根目录的 .env（参考 .env.example）。
"""
import difflib
import hashlib
import http.server
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
SNAPSHOTS = ROOT / "snapshots"
UA = "atf/1.0"

# 本地文件 → NewAPI 设置项。文件不存在就跳过，不会动线上对应的设置。
FILE_OPTIONS = {
    "HomePageContent": SITE / "home.html",
    "About": SITE / "about.html",
    "Footer": SITE / "footer.html",
    "Notice": SITE / "notice.md",
    # 用户协议、隐私政策：后台一旦非空，注册页就会要求勾选同意
    "legal.user_agreement": SITE / "legal" / "user-agreement.html",
    "legal.privacy_policy": SITE / "legal" / "privacy-policy.html",
}
# preview 命令可预览的页面
PREVIEW_PAGES = {
    "home": SITE / "home.html",
    "about": SITE / "about.html",
    "agreement": SITE / "legal" / "user-agreement.html",
    "privacy": SITE / "legal" / "privacy-policy.html",
}
# site/site.json 里可写的设置项（如 Logo、SystemName）。
# Logo 写相对路径（如 "brand/logo-mark-256.png"）时，会变成 https://域名/brand/...?v=<文件哈希>
JSON_OPTIONS_FILE = SITE / "site.json"


# ---------- 基础 ----------

def die(msg):
    print(f"✗ {msg}", file=sys.stderr)
    sys.exit(1)


def load_env():
    env = {}
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("ATECH_BASE_URL", "ATECH_ADMIN_TOKEN", "ATECH_ADMIN_USER_ID"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    env.setdefault("ATECH_BASE_URL", "https://atech.fit")
    env.setdefault("ATECH_ADMIN_USER_ID", "1")
    env["ATECH_BASE_URL"] = env["ATECH_BASE_URL"].rstrip("/")
    return env


ENV = load_env()
BASE = ENV["ATECH_BASE_URL"]


_AUTH_PREFIX = ["Bearer "]  # 被拒时回退为不带前缀，成功后记住


def api(method, path, body=None, auth=True):
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if auth:
        token = ENV.get("ATECH_ADMIN_TOKEN")
        if not token:
            die("缺少 ATECH_ADMIN_TOKEN：复制 .env.example 为 .env 并填写（后台 → 个人设置 → 系统访问令牌）")
        headers["Authorization"] = f"{_AUTH_PREFIX[0]}{token}"
        headers["New-Api-User"] = ENV["ATECH_ADMIN_USER_ID"]
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        if e.code == 401 and auth and _AUTH_PREFIX[0]:
            _AUTH_PREFIX[0] = ""
            return api(method, path, body, auth)
        hint = ""
        if e.code == 401:
            hint = ("\n  令牌无效。请确认：①填的是「个人设置 → 系统访问令牌」生成的长串，不是登录密码，也不是 sk- 开头的 API Key；"
                    "②重新生成后旧令牌会作废，要用最新的；③ATECH_ADMIN_USER_ID 是这个令牌所属账号的 ID")
        die(f"{method} {path} → HTTP {e.code}：{raw[:300]}{hint}")
    except urllib.error.URLError as e:
        die(f"{method} {path} 连接失败：{e.reason}")
    try:
        res = json.loads(raw)
    except json.JSONDecodeError:
        die(f"{method} {path} 返回的不是 JSON：{raw[:200]}")
    if isinstance(res, dict) and res.get("success") is False:
        die(f"{method} {path} 失败：{res.get('message')}")
    return res.get("data") if isinstance(res, dict) else res


def live_options():
    data = api("GET", "/api/option/")
    if not isinstance(data, list):
        die(f"/api/option/ 返回格式和预期不同：{str(data)[:200]}")
    return {o.get("key"): o.get("value") for o in data if isinstance(o, dict)}


def file_hash(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()[:10]


# ---------- 本地内容 ----------

def lint_html(name, text):
    """NewAPI 先用 marked 解析再 innerHTML 插入：空行会打断 HTML 块，<script> 不会执行。"""
    errs = []
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            errs.append(f"{name}:{i} 是空行（marked 会把页面拆成几段，样式会乱）")
    if re.search(r"<script\b", text, re.I):
        errs.append(f"{name} 里有 <script>（不会执行，删掉）")
    if text.lstrip().startswith("https://"):
        errs.append(f"{name} 以 https:// 开头，NewAPI 会把它当作 iframe 地址")
    todos = re.findall(r"【(?:待填写|请核实)[^】]*】", text)
    if todos:
        errs.append(f"{name} 还有 {len(todos)} 处占位内容没填：" + "；".join(dict.fromkeys(todos)))
    return errs


def local_options():
    """返回 {设置项: (值, 来源说明)}，以及检查出的错误。"""
    out, errs = {}, []
    for key, path in FILE_OPTIONS.items():
        if path.exists():
            text = path.read_text(encoding="utf-8").rstrip("\n")
            if path.suffix == ".html":
                errs += lint_html(path.relative_to(ROOT).as_posix(), text)
            out[key] = (text, path.relative_to(ROOT).as_posix())
    if JSON_OPTIONS_FILE.exists():
        try:
            conf = json.loads(JSON_OPTIONS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            die(f"site/site.json 格式错误：{e}")
        for key, val in conf.items():
            if key.startswith("_"):
                continue
            src = "site/site.json"
            if key == "Logo" and isinstance(val, str) and not val.startswith(("http://", "https://")):
                p = SITE / val
                if not p.exists():
                    errs.append(f"Logo 文件不存在：site/{val}")
                    continue
                src = f"site/{val}"
                val = f"{BASE}/{val}?v={file_hash(p)}"
            out[key] = (str(val), src)
    return out, errs


def check_url_is_image(url):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            ctype = r.headers.get("Content-Type", "")
            if r.status != 200 or not ctype.startswith("image/"):
                return f"{url} 返回 {r.status} {ctype}，不是图片"
    except urllib.error.HTTPError as e:
        return f"{url} 返回 HTTP {e.code}（服务器还没 git pull，或 Caddy 还没切换到新配置？）"
    except urllib.error.URLError as e:
        return f"{url} 访问失败：{e.reason}"
    return None


def show_diff(key, old, new, limit=40):
    old, new = old or "", new or ""
    if "\n" not in old and "\n" not in new and len(old) < 300 and len(new) < 300:
        print(f"    线上：{old or '（空）'}\n    本地：{new}")
        return
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), "线上", "本地", lineterm="", n=1))
    for l in lines[:limit]:
        print("    " + (l if len(l) < 160 else l[:157] + "..."))
    if len(lines) > limit:
        print(f"    …… 还有 {len(lines) - limit} 行差异")


def snapshot(live, keys, tag):
    d = SNAPSHOTS / f"{datetime.now():%Y%m%d-%H%M%S}-{tag}"
    d.mkdir(parents=True, exist_ok=True)
    for k in keys:
        (d / f"{k}.txt").write_text(live.get(k) or "", encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({"base_url": BASE, "keys": list(keys)}, ensure_ascii=False, indent=2), encoding="utf-8")
    return d


def push_values(values, live):
    for k, v in values.items():
        api("PUT", "/api/option/", {"key": k, "value": v})
        print(f"  ✓ {k}")
    after = live_options()
    bad = [k for k, v in values.items() if (after.get(k) or "") != v]
    if bad:
        die(f"推送后核对不一致：{', '.join(bad)}")
    print("推送完成，线上已核对一致。浏览器里强制刷新（⌘⇧R）看效果。")


# ---------- 命令 ----------

def cmd_check(_args):
    st = api("GET", "/api/status", auth=False) or {}
    print(f"站点：{BASE}")
    print(f"NewAPI 版本：{st.get('version', '未知')}    系统名称：{st.get('system_name', '未知')}")
    live = live_options()
    print(f"管理员令牌有效（用户 ID {ENV['ATECH_ADMIN_USER_ID']}），共 {len(live)} 个设置项")
    keys = list(FILE_OPTIONS) + ["Logo", "SystemName"]
    for k in keys:
        if k in live:
            v = live[k] or ""
            print(f"  {k:<22} {len(v):>6} 字符  {v[:60].replace(chr(10), ' ')}")
        else:
            print(f"  {k:<22} ⚠ 线上没有这个设置项（这个版本的字段名可能变了）")


def cmd_diff(_args):
    local, errs = local_options()
    for e in errs:
        print(f"⚠ {e}")
    live = live_options()
    changed = 0
    for k, (v, src) in local.items():
        if k not in live:
            print(f"⚠ {k}：线上没有这个设置项")
        if (live.get(k) or "") == v:
            print(f"= {k}（{src}）无变化")
        else:
            changed += 1
            print(f"≠ {k}（{src}）")
            show_diff(k, live.get(k), v)
    print(f"\n共 {changed} 项有变化")
    return local, live, errs, changed


def cmd_push(args):
    """push [设置项...] [--yes]：不写设置项就推送全部有变化的项。有问题的项会被拦下，其余照常推送。"""
    only = [a for a in args if not a.startswith("-")]
    local, live, errs, changed = cmd_diff(args)
    if only:
        unknown = [k for k in only if k not in local]
        if unknown:
            die(f"本地没有这些设置项：{', '.join(unknown)}（可选：{', '.join(local)}）")
        local = {k: v for k, v in local.items() if k in only}
    blocked = {k for k, (_, src) in local.items() for e in errs if e.startswith(src)}
    if blocked:
        print(f"\n⚠ 这些项有问题，本次不推送：{', '.join(sorted(blocked))}")
    todo = {k: v for k, (v, _) in local.items() if (live.get(k) or "") != v and k not in blocked}
    if not todo:
        print("没有可推送的变化")
        return
    missing = [k for k in todo if k not in live]
    if missing:
        die(f"线上没有这些设置项，为安全起见不推送：{', '.join(missing)}")
    if "Logo" in todo and todo["Logo"].startswith(BASE):
        err = check_url_is_image(todo["Logo"])
        if err:
            die(err)
    snap = snapshot(live, todo.keys(), "before-push")
    print(f"\n已快照线上内容：{snap.relative_to(ROOT)}（回滚用 restore）")
    if "--yes" not in args and input(f"确认推送 {len(todo)} 项到 {BASE}？[y/N] ").strip().lower() != "y":
        print("已取消")
        return
    push_values(todo, live)


def cmd_restore(args):
    if not args:
        snaps = sorted(SNAPSHOTS.glob("*/meta.json")) if SNAPSHOTS.exists() else []
        print("用法：atf.py restore <快照目录>\n可用快照：")
        for m in snaps[-10:]:
            print("  " + m.parent.relative_to(ROOT).as_posix())
        return
    d = (ROOT / args[0]) if not Path(args[0]).is_absolute() else Path(args[0])
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    values = {k: (d / f"{k}.txt").read_text(encoding="utf-8") for k in meta["keys"]}
    live = live_options()
    for k, v in values.items():
        print(f"{'=' if (live.get(k) or '') == v else '≠'} {k}")
    values = {k: v for k, v in values.items() if (live.get(k) or "") != v}
    if not values:
        print("线上已和快照一致")
        return
    snap = snapshot(live, values.keys(), "before-restore")
    print(f"已快照当前线上内容：{snap.relative_to(ROOT)}")
    if input(f"确认用 {d.name} 恢复 {len(values)} 项？[y/N] ").strip().lower() != "y":
        print("已取消")
        return
    push_values(values, live)


PREVIEW_PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ATF 首页预览</title>
<style>
body{margin:0;background:#F6F8FB}html.dark body{background:#0B0F17}
#pv-bar{position:fixed;right:12px;bottom:12px;z-index:99999;display:flex;gap:8px;align-items:center;font:12px -apple-system,sans-serif}
#pv-bar button{padding:6px 10px;border-radius:6px;border:1px solid #888;background:#fff;cursor:pointer}
#pv-err{display:none;position:fixed;left:12px;right:12px;top:12px;z-index:99999;padding:10px 12px;border-radius:8px;background:#fff1f0;color:#a8071a;border:1px solid #ffa39e;font:13px/1.6 -apple-system,sans-serif;white-space:pre-wrap}
</style></head>
<body theme-mode="light">
<div id="pv-err"></div>
<div id="pv-root"></div>
<div id="pv-bar"><span id="pv-time"></span><button onclick="toggleTheme()">深色 / 浅色</button></div>
<script>
function toggleTheme(){var d=document.documentElement.classList.toggle('dark');document.body.setAttribute('theme-mode',d?'dark':'light');localStorage.setItem('pv-dark',d?'1':'')}
if(localStorage.getItem('pv-dark'))toggleTheme();
var last='';
function poll(){fetch('/__content').then(function(r){return r.json()}).then(function(j){
 if(j.html!==last){last=j.html;document.getElementById('pv-root').innerHTML=j.html;document.getElementById('pv-time').textContent='已刷新 '+new Date().toLocaleTimeString()}
 var e=document.getElementById('pv-err');e.style.display=j.errors.length?'block':'none';e.textContent='上线前要修复：\\n'+j.errors.join('\\n');
}).catch(function(){}).finally(function(){setTimeout(poll,800)})}
poll();
</script></body></html>"""


def cmd_preview(args):
    """preview [home|about|agreement|privacy] [端口]"""
    port = next((int(a) for a in args if a.isdigit()), 8765)
    name = next((a for a in args if a in PREVIEW_PAGES), "home")
    page = PREVIEW_PAGES[name]
    if not page.exists():
        die(f"{page.relative_to(ROOT)} 不存在")

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(SITE), **kw)

        def log_message(self, *a):
            pass

        def send_bytes(self, body, ctype):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                return self.send_bytes(PREVIEW_PAGE.encode("utf-8"), "text/html; charset=utf-8")
            if self.path == "/__content":
                text = page.read_text(encoding="utf-8")
                body = json.dumps({"html": text, "errors": lint_html(page.name, text)}, ensure_ascii=False)
                return self.send_bytes(body.encode("utf-8"), "application/json; charset=utf-8")
            return super().do_GET()  # /brand/... 直接读 site/brand/

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{port}/"
    print(f"预览：{url}  （在 VSCode 里改 {page.relative_to(ROOT)}，保存后自动刷新；Ctrl+C 退出）")
    print("提示：本地没有 NewAPI 自己的全局样式和顶栏，最终效果以线上为准。")
    if sys.platform == "darwin":
        os.system(f"open {url}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出预览")


COMMANDS = {"check": cmd_check, "diff": cmd_diff, "push": cmd_push, "restore": cmd_restore, "preview": cmd_preview}

if __name__ == "__main__":
    argv = sys.argv[1:]
    if "#" in argv:  # zsh 默认不把行内 # 当注释，粘贴带注释的命令时丢掉 # 之后的内容
        argv = argv[: argv.index("#")]
    if not argv or argv[0] not in COMMANDS:
        print(__doc__)
        sys.exit(0 if not argv else 1)
    COMMANDS[argv[0]](argv[1:])
