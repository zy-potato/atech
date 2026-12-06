# ATech Token Factory — 部署仓库

ATech 是基于开源项目 NewAPI（QuantumNous/new-api）搭建的 API 中转站。本仓库（GitHub zy-potato/atech，Mac 本地在 `~/Personal/ATech/atech`）就是服务器上的 `/root/newapi` 目录，只存部署配置和站点内容，**不含 NewAPI 源码**：服务运行的是官方 Docker 镜像。

工作流：Mac 上改文件 → `git push` → 服务器 `git pull && docker compose up -d`。站点内容（首页、Logo）用 `scripts/atf.py` 从 Mac 直接推到后台，不需要登录服务器。

## 部署结构
- `docker-compose.yml`：new-api、aurora、caddy 三个服务。改它之前先读一遍，以实际内容为准
- `caddy/Caddyfile`：HTTPS + 反向代理；`/brand/*` 直接托管 `site/brand/` 里的文件，其余转给 new-api。挂载的是整个 `caddy/` 目录（单文件挂载在 git pull 后会读到旧文件）。改完热加载：`docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile`
- `data/one-api.db`：SQLite 数据库，存用户、令牌、余额、渠道 Key，以及首页、Logo 等后台设置。**最重要的文件**，任何操作前先备份：`sqlite3 data/one-api.db ".backup backups/one-api-$(date +%F-%H%M).db"`
- `caddy_data/`：Let's Encrypt 证书和私钥，不进 Git
- `site/`：站点内容（见下）
- `scripts/atf.py`：站点内容推送工具（见下）
- 服务器在美国，以 root 用户登录；域名 atech.fit

## 运维规则
- 重启、升级、改 compose 之前：先备份数据库，并告诉用户会不会中断服务
- 升级 NewAPI：拉取新镜像前记下当前镜像版本，以便回滚
- 密钥只放在 `.env`，不写进 compose 文件，不提交到 Git
- 删除文件、`docker compose down`、改防火墙或 SSH 设置前，必须先征得用户确认
- 需要在服务器上执行的命令，写出来让用户自己执行

## 品牌与站点
- API Base URL：https://atech.fit（Anthropic 协议不带 /v1；OpenAI 协议用 https://atech.fit/v1）
- 主推模型：Claude、GPT、Gemini 全系，卖点是超低倍率；目标用户是个人开发者（Claude Code、Codex、Vibe Coding）
- 主色：蓝 #0A6CFF，辅色：青绿 #1FD1B5；深色背景 #0B0F17，浅色背景 #F6F8FB
- 字体只用系统字体栈，不引入 Google Fonts（国内访问慢）
- Logo 文件在 `site/brand/`，线上地址 `https://atech.fit/brand/<文件名>`（自己托管，不再用 imgchr）
  - `logo-mark.svg`：图标矢量源文件（按 512 PNG 精确重绘，蓝色渐变 #0A6CFF→#2396FF；三个白点是镂空的，深色背景下显示为背景色）
  - `logo-mark-256.png`：后台 Logo 设置用的图（导航栏和网站图标）
  - `logo-mark-512.png`：原始图标
  - `favicon.ico`（16/32/48）、`apple-touch-icon.png`（180，白底）：由 Caddy 直接接管 `/favicon.ico` 和 `/apple-touch-icon*.png`。NewAPI 的 HTML 写死了 `/favicon.ico`，Safari 地址栏和收藏夹不认后台 Logo 设置，所以换 Logo 时这两个也要重新生成
  - `logo-full-light.png` / `logo-full-dark.png`：横版 Logo（浅色/深色背景用），已裁掉原图右侧多余的空白
  - `logo-full-on-light.png` / `logo-full-on-dark.png`：横版原图（右侧有约 1/3 空白），保留备查
- 横版 Logo 的文字没有矢量源（原图字体未知），要更高清需要重新出图

## 站点内容与 atf 工具
| 文件 | 后台设置项 |
|---|---|
| `site/home.html` | 首页内容 HomePageContent |
| `site/about.html` | 关于 About（品牌故事：洛杉矶网关；已上线 2026-12-06） |
| `site/legal/user-agreement.html` | 用户协议 `legal.user_agreement`，页面 `/user-agreement` |
| `site/legal/privacy-policy.html` | 隐私政策 `legal.privacy_policy`，页面 `/privacy-policy` |
| `site/footer.html`（可选） | 页脚 Footer |
| `site/notice.md`（可选） | 公告 Notice |

- 用户协议/隐私政策一旦非空，注册页会要求勾选同意。文件里的 `【待填写…】`/`【请核实…】` 占位没填完时，atf 会拒绝推送这一项（其他项照常推）
- `push About` 可以只推指定项；`preview about|agreement|privacy` 可预览其他页面
- 每个页面的 `<style>` 各自独立（SPA 切页时只加载当前页的内容），通用重置写成 `.atf :where(h1,h2,h3,p){margin:0}`，不要写成 `.atf p{margin:0}`，否则会盖掉 `.atf-xxx` 单类上的间距
| `site/site.json` | Logo（写相对路径，推送时自动加 `?v=<文件哈希>` 防缓存）、SystemName 等 |

```
python3 scripts/atf.py preview   # 本地实时预览首页，保存即刷新，可切换深浅色
python3 scripts/atf.py check     # 检查令牌、看线上版本和设置项
python3 scripts/atf.py diff      # 本地 vs 线上
python3 scripts/atf.py push      # 推送（自动快照到 snapshots/，确认后才推）
python3 scripts/atf.py restore snapshots/<目录>   # 回滚
```
- 管理员令牌放在仓库根目录 `.env`（模板 `.env.example`）。这个令牌有 root 权限，只放在 Mac 上
- 改了 Logo 文件：先让服务器 `git pull`（Caddy 立即能读到新文件），再 `atf push`；push 前会检查 Logo 地址能不能访问

## 前端显示补丁（site/patches/、scripts/patch_wallet.py）
- 钱包/充值页原本把美元面额乘以 Price（6.897）显示成人民币。补丁改为：预设卡片和「待支付金额」显示美元（$1、到账 100 ATech🪙），确认弹窗的「实付」保留易支付实际收款的人民币（¥6.9）
- **只改显示**：下单仍调用 `/api/user/pay` 传美元面额，后端按后台 Price 算收款金额；脚本会校验下单代码没被改动
- 机制：脚本从线上下载钱包页 JS（`/static/js/async/<id>.<hash>.js`），精确替换几处显示代码后写入 `site/patches/` 同路径；Caddy 对 `/static/*` 优先返回 `site/patches/` 里存在的文件。不改 Go 代码、不重建镜像
- **每次升级 NewAPI 后**：重跑 `python3 scripts/patch_wallet.py` → commit/push → 服务器 git pull（无需重启）。不重跑也不会坏，只是钱包页回到原来的人民币显示。脚本替换失败会直接报错、不生成文件，需要按新版本代码调整替换规则
- NewAPI 前端是 AGPL-3.0：修改后的前端提供给用户使用，应能向用户提供修改源码（即这个脚本）

## 首页（site/home.html）
- NewAPI 会先用 marked 做 Markdown 解析，再用 innerHTML 插入，所以内容里不能有空行，不能用 `<script>`（atf 会自动检查）
- 所有样式类名以 `.atf` 开头；夜间模式靠 `body[theme-mode="dark"]` 和 `html.dark` 两个选择器切换，尚未在线上实测
- 链接：`https://atech.fit/keys`（令牌页，已核对）、`/register`、`/pricing`；示例模型名需要按模型广场实际情况核对
- 标签页切换用的是 `<input>` + `:checked`，需要在线上确认 `<input>` 没有被过滤
- 页面上不编造数据（可用率、用户数等），有真实数据再加；文档、交流群、状态页的链接目前都还没有

## 已知问题（2026-12-04 排查）
- SSH：root 只能用密码登录，`authorized_keys` 是空的，ufw 没开。计划改为密钥登录
- aurora（ChatGPT 网页版转 API 网关）的 8080 端口对公网开放、没有鉴权；是否有渠道在用还没确认
- 服务器上没有安装 sqlite3，也没有任何备份和 cron
- 三个镜像都用 `:latest`；new-api 当前镜像 ID `sha256:3015ce453f9a…f015`（2026-12-04）
- 没有设置 `SESSION_SECRET`，每次重启 new-api 所有用户都会被登出
- 钱包页金额输入用 `parseInt`、下单用 `Math.floor`，只能充整数美元；后台 MinTopUp=0.5，但页面上 0.5 美元实际充不进去（2026-12-06 发现，首页写着「0.5 美元起充」）
