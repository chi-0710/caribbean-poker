# 加勒比扑克（1 庄 + 6 闲 · 7 人实时联机）

基于 **FastAPI + WebSocket + SQLAlchemy 2.0 (MySQL 8.0) + Vue 3 (TypeScript + Pinia + Tailwind CSS)** 实现的加勒比扑克全栈 Web 应用。

## 核心特性

- **1 庄 + 6 闲同桌竞技**：满足 `1 庄 + 至少 1 闲（1~6 人）` 即可开局；局中空位随时可入座并自动于下一局参战。
- **真人坐庄与爆仓风控**：上庄需达到房间最低门槛（默认 2,000 / 5,000），采用「先收后赔 + 本金全退 + 盈利等比例封顶」机制；余额低于门槛或破产自动下庄开放抢庄。
- **服务端权威防作弊**：所有洗牌（`secrets.SystemRandom`）、发牌、牌型评估与结算均在后端完成，WebSocket 按连接定向脱敏推牌；决策阶段庄家同样仅见 1 明 4 暗。
- **账务事务一致性**：MySQL 8.0 持久化用户、房间、牌局明细及不可变筹码流水，结算采用按 `user_id` 升序 `SELECT ... FOR UPDATE` 行锁事务。
- **Vue 3 桌面体验**：含账号登录与注册按钮（赠送 10,000 初始筹码）、3D 翻牌动画、实时手牌牌型提示、服务端统一下发赔率表弹窗、Web Audio 合成音效（可静音）、历史战绩与筹码流水。

---

## 本地开发运行（Conda 环境：`caribbean-poker`）

### 1. 激活环境
```bash
conda activate caribbean-poker
```
> 请在 `.env` 中配置 MySQL 异步连接串 `DATABASE_URL`（格式：`mysql+aiomysql://user:password@127.0.0.1:3306/caribbean_poker?charset=utf8mb4`），首次启动前可执行 `alembic upgrade head` 初始化表结构。

### 2. 启动后端（双端口：玩家端 `8001` + 管理端 `8002`）
```bash
python server.py
```
> 也可仅启动玩家端开发热重载：`uvicorn main:app --reload --host 127.0.0.1 --port 8001`

### 3. 启动前端（玩家端 `5173` / 管理端 `5174`，另开终端）
```bash
cd frontend
npm run dev        # 玩家端 http://localhost:5173
# npm run dev:admin # 管理端 http://localhost:5174
# npm run build:admin # 若直接通过 8002 端口访问管理端静态页，请先构建 dist-admin
```
打开浏览器访问 `http://localhost:5173`（可多开 2~7 个无痕/不同浏览器窗口测试多人联机）。

### 4. 运行自动化测试（含 2 万局蒙特卡洛 RTP 验证与 7 人并发测试）
```bash
pytest -v
```

---

## 全新远程 Linux 服务器一键部署（MySQL 8.0 + Docker Compose）

1. 在服务器上安装 Docker 与 Docker Compose 插件：
   ```bash
   sudo apt update && sudo apt install -y docker.io docker-compose-v2
   sudo systemctl enable --now docker
   ```
2. 上传本项目代码到服务器（如 `/opt/caribbean-poker`），复制模板生成 `deploy/.env` 并配置生产密码与密钥：
   ```bash
   cd /opt/caribbean-poker
   cp deploy/.env.example deploy/.env
   ```
   至少替换 `MYSQL_ROOT_PASSWORD`、`MYSQL_PASSWORD`、`SECRET_KEY`、`ADMIN_JWT_SECRET_KEY`（与 `SECRET_KEY` 不同且均 ≥ 32 位）、`ADMIN_BOOTSTRAP_PASSWORD` 与 `CORS_ORIGINS`（填实际访问的 `http(s)://服务器IP或域名`）。
3. 一键构建并启动 MySQL + FastAPI（双端口）+ Vue 3 (Nginx)：
   ```bash
   sudo docker compose -f deploy/docker-compose.yml up -d --build
   ```
4. 在云服务器安全组和防火墙放行 `80`（及配置 HTTPS 后的 `443`）端口，访问 `http://你的服务器IP` 即可开始游戏。
   - 后台管理端口（默认 `127.0.0.1:8002`）仅绑定宿主机回环地址，推荐通过 SSH 端口转发访问：`ssh -L 8002:127.0.0.1:8002 user@你的服务器IP`，随后本地打开 `http://127.0.0.1:8002`。

> [!IMPORTANT]
> **单 Worker 部署约束**：实时牌桌状态（`TableEngine`）与 WebSocket 广播器（`InMemoryBroadcaster`）均保存在单进程内存中。部署生产后端时**必须保持单 worker 模式**（不要给 `uvicorn` 传入 `--workers > 1`），否则不同 worker 之间的牌局状态与推送会错乱。如需多实例水平扩展，需先将广播器与牌局状态迁移至 Redis Pub/Sub 等共享存储。
