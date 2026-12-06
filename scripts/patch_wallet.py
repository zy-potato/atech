#!/usr/bin/env python3
"""patch_wallet：生成钱包/充值页的前端显示补丁（只改显示，不改下单逻辑）。只用标准库。

做什么：
  1. 从线上下载 NewAPI 钱包页的 JS 文件（文件名带构建哈希）
  2. 按文字精确替换几处「显示」代码，每处必须恰好匹配一次，否则不生成
  3. 写到 site/patches/<同路径>，Caddy 会优先返回这个文件，其余请求照常转给 NewAPI

改动效果（汇率和货币符号在生成时从 /api/status 读取）：
  - 预设金额卡片：大字显示美元面额（$1），小字显示「到账 100 ATech🪙」
  - 「待支付金额」：显示美元面额（$1）
  - 确认支付弹窗：充值金额显示「$1（100 ATech🪙）」，实付保留易支付实际收款的人民币（¥6.90）
  - 提交订单的代码不动：仍然把美元面额传给 /api/user/pay，后端按后台 Price 计算收款金额

什么时候要重跑：每次升级 NewAPI 之后。新版本的文件名变了，旧补丁自动失效（页面回到原样，不会坏）。
如果新版本的代码结构变了导致替换失败，脚本会报错退出，不会生成半成品。

用法（在仓库根目录）：
  python3 scripts/patch_wallet.py           生成补丁，并用 node 检查语法（如果装了 node）
  python3 scripts/patch_wallet.py --check   只检查线上当前版本能不能打补丁，不写文件

许可：NewAPI 前端以 AGPL-3.0 发布，本脚本即对其前端的修改说明。
"""
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATCH_ROOT = ROOT / "site" / "patches"
SNAPSHOTS = ROOT / "snapshots"
BASE = "https://atech.fit"
UA = "atf-patch/1.0"
WALLET_ROUTE = '"/_authenticated/wallet/"'
WALLET_MARKER = '"Amount to pay:"'


def die(msg):
    print(f"✗ {msg}", file=sys.stderr)
    sys.exit(1)


def get(path):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8")


def js(s):
    """Python 字符串 → 纯 ASCII 的 JS 字符串字面量（中文和 emoji 用 \\u 转义，避免编码问题）"""
    return json.dumps(s, ensure_ascii=True)


def find_wallet_chunk():
    html = get("/")
    entry = re.search(r'src="(/static/js/index\.[0-9a-f]+\.js)"', html)
    if not entry:
        die("首页 HTML 里找不到 /static/js/index.*.js")
    index = get(entry.group(1))
    m = re.search(r'"static/js/async/"\+e\+"\."\+\((\{[^}]*\})\)\[e\]', index) or \
        re.search(r'"static/js/async/"\+e\+"\."\+\((\{[^}]*\})\)', index)
    if not m:
        die("index.js 里找不到异步文件的哈希表（前端构建方式可能变了）")
    hashes = dict(re.findall(r'(\d+):"([0-9a-f]+)"', m.group(1)))
    i = index.find(WALLET_ROUTE)
    if i < 0:
        die("index.js 里找不到钱包页路由")
    ids = [c for c in re.findall(r'\.e\((\d+)\)', index[i:i + 800]) if c in hashes]
    for cid in reversed(ids):
        path = f"/static/js/async/{cid}.{hashes[cid]}.js"
        text = get(path)
        if WALLET_MARKER in text:
            return path, text
    die("钱包页相关文件里找不到「Amount to pay:」（前端结构可能变了）")


def build_replacements(rate, symbol):
    credited = js(f" {symbol}")
    return [
        (
            "预设卡片：不乘汇率，按美元面额计算",
            "{displayValue:n,actualPrice:r,savedAmount:c,hasDiscount:o}=(0,er.k)(e.value,C,s,A)",
            "{displayValue:n,actualPrice:r,savedAmount:c,hasDiscount:o}=(0,er.k)(e.value,1,s,1)",
        ),
        (
            "预设卡片大字：加 $",
            'children:[(0,t.jsx)("div",{className:"text-base font-semibold sm:text-lg",children:(0,g.ZV)(n)})',
            'children:[(0,t.jsx)("div",{className:"text-base font-semibold sm:text-lg",children:"$"+(0,er.vv)(n)})',
        ),
        (
            "预设卡片小字：显示到账的站内货币",
            ':Q("Pay {{amount}}",{amount:(0,er.vv)(r)})',
            f':{js("到账 ")}+(0,er.vv)(e.value*{rate})+{credited}',
        ),
        (
            "预设卡片小字（有折扣时）：金额加 $",
            "values:{amount:(0,er.vv)(r),saved:(0,er.vv)(c)}",
            'values:{amount:"$"+(0,er.vv)(r),saved:"$"+(0,er.vv)(c)}',
        ),
        (
            "待支付金额：显示美元面额",
            'children:Q("Amount to pay:")}),u?(0,t.jsx)(y.E,{className:"h-5 w-16"}):(0,t.jsx)("span",{className:"text-sm font-semibold",children:(0,er.vv)(d)})',
            'children:Q("Amount to pay:")}),u?(0,t.jsx)(y.E,{className:"h-5 w-16"}):(0,t.jsx)("span",{className:"text-sm font-semibold",children:"$"+(0,er.vv)(c)})',
        ),
        (
            "确认弹窗·充值金额：$面额（站内货币）",
            "children:(0,M.QO)(i*m,{digitsLarge:2,digitsSmall:2,abbreviate:!1})",
            f'children:"$"+(0,er.vv)(i)+{js("（")}+(0,er.vv)(i*{rate})+{js(f" {symbol}）")}',
        ),
        (
            "确认弹窗·实付：标明人民币（易支付实际收款金额）",
            'children:[(0,t.jsx)("span",{className:"text-2xl font-semibold",children:(0,er.vv)(l)}),x&&(0,t.jsx)("span",{className:"text-muted-foreground text-sm line-through",children:(0,er.vv)(h)})',
            'children:[(0,t.jsx)("span",{className:"text-2xl font-semibold",children:"\\u00a5"+(0,er.vv)(l)}),x&&(0,t.jsx)("span",{className:"text-muted-foreground text-sm line-through",children:"\\u00a5"+(0,er.vv)(h)})',
        ),
    ]


def main():
    check_only = "--check" in sys.argv
    status = json.loads(get("/api/status")).get("data") or {}
    rate = status.get("custom_currency_exchange_rate")
    symbol = (status.get("custom_currency_symbol") or "").strip()
    if status.get("quota_display_type") != "CUSTOM" or not rate or not symbol:
        die(f"后台没有启用自定义货币显示（quota_display_type={status.get('quota_display_type')}），补丁需要它")
    print(f"NewAPI {status.get('version')}；站内货币：1 美元 = {rate} {symbol}；易支付单价 Price = {status.get('price')}")

    path, text = find_wallet_chunk()
    print(f"钱包页文件：{path}（{len(text)} 字节）")

    patched = text
    problems = []
    for name, old, new in build_replacements(rate, symbol):
        n = patched.count(old)
        if n != 1:
            problems.append(f"「{name}」匹配到 {n} 处（应为 1）")
            continue
        patched = patched.replace(old, new)
        print(f"  ✓ {name}")
    if problems:
        die("这个版本的前端代码和补丁不匹配，未生成任何文件：\n  " + "\n  ".join(problems))
    for must in ("/api/user/pay", "/api/user/amount"):
        if text.count(must) != patched.count(must):
            die(f"安全检查失败：{must} 的调用代码被改动了")

    if check_only:
        print("可以打补丁（--check 模式，未写文件）")
        return

    out = PATCH_ROOT / path.lstrip("/")
    if out.parent.exists():
        for old_file in out.parent.glob("*.js"):
            if old_file != out:
                old_file.unlink()
                print(f"  删除旧补丁：{old_file.relative_to(ROOT)}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(patched, encoding="utf-8")
    SNAPSHOTS.mkdir(exist_ok=True)
    (SNAPSHOTS / f"wallet-original-{out.name}").write_text(text, encoding="utf-8")
    print(f"已生成：{out.relative_to(ROOT)}（原文件存于 snapshots/ 供对比）")

    if shutil.which("node"):
        r = subprocess.run(["node", "--check", str(out)], capture_output=True, text=True)
        if r.returncode != 0:
            out.unlink()
            die(f"node 语法检查失败，已删除生成的文件：\n{r.stderr[:500]}")
        print("node 语法检查通过")
    else:
        print("⚠ 没有 node，跳过语法检查")
    print("下一步：git commit + push，服务器 git pull 即生效（Caddy 直接读文件，无需重启）")


if __name__ == "__main__":
    main()
