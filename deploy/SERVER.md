# 部署到服务器（域名 agentdesk.2007116.xyz）

> 目标：评审期间电脑关机、断网，`https://agentdesk.2007116.xyz` 依然能打开。
> 后端是单进程 FastAPI + SQLite，1G 内存 / 20G 硬盘够用。

## 先判断服务器是不是真正「有公网 IP」

`172.16.29.50` 属于私网段（172.16.0.0/12），外网到不了。两种情况：

| 情况 | 判断方法（服务器上执行） | 走哪个方案 |
|---|---|---|
| 云主机自带公网 IP（阿里/腾讯/华为等） | `curl -4 ifconfig.me` 返回一个公网 IP | **方案 A**：Caddy 直接签证书，需要 80/443 放行 |
| 只有内网 IP，或位于公司/学校 NAT 之后 | 同上返回的仍是 `172./10./192.168.` 段 | **方案 C**：Cloudflare Tunnel，不需要公网 IP、不用开端口 |

境内主机的额外限制：`.xyz` 未备案 + 80/443 绑域名进出可能被拦。**方案 C 不受这条影响**，因为流量是服务器主动外连 Cloudflare，再回源到本机 HTTP。

## 方案 C：Cloudflare Tunnel（内网服务器首选）

需要：域名 `2007116.xyz` 已在 Cloudflare 账号里（已确认在，NS 为 `betty/evan.ns.cloudflare.com`）。

### C-1 建隧道（浏览器 1 分钟）

Cloudflare 控制台 → **Zero Trust** → **Networks → Tunnels** → **Create a tunnel** → 选 **Cloudflared**，名字填 `agentdesk`，保存后页面给出一个 token（`eyJh...`）。

同一页切到 **Public Hostname** 标签 → **Add a public hostname**：

| 字段 | 值 |
|---|---|
| Subdomain | `agentdesk` |
| Domain | `2007116.xyz` |
| Type | `HTTP` |
| URL | `localhost:8000` |

保存后 Cloudflare 自动建 CNAME，不需要手动加 A 记录。

### C-2 服务器上跑（一条命令）

```bash
MODE=tunnel \
SITE_ADDRESS=agentdesk.2007116.xyz \
LLM_API_KEY=sk-你的key \
CLOUDFLARE_TUNNEL_TOKEN=eyJh...你刚复制的token \
NPM_REGISTRY=https://registry.npmmirror.com \
bash -c "$(curl -fsSL https://raw.githubusercontent.com/vesoandrei181-oss/agentdesk/main/deploy/deploy.sh)"
```

脚本会：装 Docker → 拉代码 → 写 `deploy/.env` → 构建镜像（前端在镜像内构建）→ 灌演示数据 → `docker-compose.tunnel.yml` 起 api（只绑 `127.0.0.1:8000`）→ 装 cloudflared 并注册 systemd 服务。

### C-3 验收

```bash
curl -s http://127.0.0.1:8000/api/health      # 本机
curl -s https://agentdesk.2007116.xyz/api/health   # 公网
systemctl status cloudflared --no-pager        # 隧道常驻
```

浏览器打开 `https://agentdesk.2007116.xyz`，`demo@agentdesk.dev` / `Demo@2026` 登录。之后服务器关机/重启都会自动恢复（`restart: unless-stopped` + `systemctl enable`）。

## 方案 A：服务器有公网 IP，Caddy 直接签证书

见文末「手动部署」，或：

```bash
SITE_ADDRESS=agentdesk.2007116.xyz LLM_API_KEY=sk-你的key bash deploy/deploy.sh
```

前提：DNS 里 `agentdesk` 的 A 记录指向该公网 IP（灰色云 / DNS only），云厂商安全组放行 80/443。

## 手动部署（不用脚本）

```bash
curl -fsSL https://get.docker.com | sh
git clone https://github.com/vesoandrei181-oss/agentdesk.git /opt/agentdesk
cd /opt/agentdesk
cp deploy/.env.example deploy/.env && nano deploy/.env   # 填 LLM_API_KEY / SECRET_KEY / SITE_ADDRESS

# 有公网 IP
docker compose -f deploy/docker-compose.yml up -d --build
# 内网 / 走隧道：docker compose -f deploy/docker-compose.tunnel.yml up -d --build

docker compose -f deploy/docker-compose.yml run --rm --entrypoint python api apps/api/seed/demo.py --force
```

### 本地语音转写模型（可选）

录音转写用 faster-whisper（依赖已在 `apps/api/requirements.txt` 里）。模型约 480 MB，不进 git，两种放法：

```bash
# 推荐：提前放进 models/，compose 已把它挂到 /app/models
docker compose -f deploy/docker-compose.yml run --rm \
  -e HF_ENDPOINT=https://hf-mirror.com --entrypoint python api -c \
  "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-small', local_dir='/app/models/faster-whisper-small')"
```

不提前下也可以：第一次在页面上点「开始转写」时会自动下载到 `models/hf-cache`，只是首次等待更久。内存方面 small + int8 单进程常驻约 1–1.5 GB，小内存机器把 Dockerfile 里的 `--workers 2` 改成 `--workers 1`。

## 4. 不用 Docker 的裸机方案（可选）

```bash
apt-get update && apt-get install -y python3.12-venv python3-pip caddy
cd /opt/agentdesk
python3 -m venv .venv && .venv/bin/pip install -r apps/api/requirements.txt
mkdir -p apps/web/dist && cp -r <本地构建好的 dist>/* apps/web/dist/   # 或 scp -r 上传
PYTHONPATH=apps/api .venv/bin/python apps/api/seed/demo.py --force
```

systemd 单元 `/etc/systemd/system/agentdesk.service`：

```ini
[Unit]
Description=AgentDesk
After=network.target

[Service]
WorkingDirectory=/opt/agentdesk
Environment=PYTHONPATH=/opt/agentdesk/apps/api
Environment=LLM_API_KEY=sk-你的key
Environment=SECRET_KEY=换成随机字符串
ExecStart=/opt/agentdesk/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2
Restart=always

[Install]
WantedBy=multi-user.target
```

`/etc/caddy/Caddyfile`：

```
agentdesk.2007116.xyz {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8000
}
```

```bash
systemctl daemon-reload && systemctl enable --now agentdesk caddy
```

裸机方案的转写模型同样放 `/opt/agentdesk/models/faster-whisper-small`（首次转写也能自动下载），内存不足时把 `--workers 2` 改为 `--workers 1`。

## 5. 上线后要改的文件

域名生效后，把这三处 URL 从 `*.trycloudflare.com` 换成 `https://agentdesk.2007116.xyz`，然后提交：

- `README.md` 顶部「在线演示」
- `deploy/README.md` 顶部「当前在线演示」
- `docs/交付清单.md` 第 13 行

## 6. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 证书申请失败 | 80/443 没放行，或 DNS 还没生效 | 安全组放行 + `dig agentdesk.2007116.xyz` 确认 |
| 502 | api 容器没起来 | `docker compose logs api`，多半是 `LLM_API_KEY` 为空 |
| 页面 404 白屏 | 构建产物路径不对 | 确认镜像里 `/app/apps/web/dist/index.html` 存在 |
| 登录后 401 反复跳转 | `SECRET_KEY` 变了导致旧 token 失效 | 重新登录即可 |
| 中文导出 Word 乱码 | 镜像缺字体 | Dockerfile 里已装 `fonts-noto-cjk`，裸机方案要 `apt install fonts-noto-cjk` |
| 录音转写返回 503 | 依赖没装好或模型下载失败 | `docker compose logs api` 看 `AsrUnavailable` 原因，检查 `models/` 挂载与网络 |
