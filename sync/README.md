# sync · 简记云端同步服务

简记录账 App（jianji 仓库根目录的 Android 工程）的云端镜像 + AI 只读查询服务。同仓子项目，目录 `sync/`，部署独立。

- **备份**：接收 App 推送的全量快照（SnapshotV1），落 PostgreSQL，带版本历史、误删熔断、滚动保留
- **AI 只读查询**：HTTP + MCP 接口，服务端算好数字，AI 只引用不计算

接口契约、指纹规则与熔断协议以 `app/` 下的实现为准（`canonical.py` / `validate.py` / `sync.py`）。

## 里程碑

- [x] M1：sync 核心 + 镜像 + 去重/熔断 + versions/export/meta —— 已在服务器通过集成冒烟
- [x] M2：只读接口 categories/transactions/stats + 口径 golden 对账 —— 已在服务器通过集成验收
- [x] M3：MCP 只读挂载（`/mcp`，READ_KEY 鉴权）—— 与 M2 同一数据层，已在服务器通过集成验收
- [x] M4：单客户端配对锁定（`/api/pair`、`/api/unpair`，写接口身份守卫）—— 已在服务器通过集成验收

## 接口一览

统一前缀 `/api`；鉴权均为 `Authorization: Bearer <key>`。

| 接口 | key | 说明 |
| --- | --- | --- |
| `POST /sync?force=` | SYNC | 推送全量快照（409 = 疑似误删熔断） |
| `GET /versions` / `GET /export?version=` | SYNC | 版本列表 / 按版本导出（App 恢复用） |
| `POST /pair` | SYNC | 客户端配对探测（保存配置时调用；被占 409） |
| `POST /unpair` | SYNC | 解除配对（App「接管此服务器」/ 重装救急） |
| `GET /meta` | READ | 版本、计数、最新业务日期 |
| `GET /categories?includeDeleted=` | READ | 分类清单，排序同 App（type, sortOrder, name） |
| `GET /transactions?from=&to=&type=&keyword=&categoryIds=&page=&pageSize=` | READ | 明细分页（date/createdAt 倒序，pageSize ≤ 200，区间 ≤ 3700 天） |
| `GET /stats?from=&to=&type=` | READ | 合计 / 分类合计 / 每日合计 / 每日分类合计（整数分 + 元字符串） |

未带 key、key 错误、SYNC/READ 混用一律 401，不区分原因。统计口径与 App Room SQL 对齐，
golden fixture（`dev/tests/sync/fixtures/query_cases.json`）是双端对账的裁判。

## 单客户端配对（M4）

一台数据同步服务器在同一时刻只接受一台同步设备。App 保存服务器与密钥时先调用
`POST /api/pair`（body `{"clientId"}`，身份为本机生成的 UUID）探测：未配对则抢占，
已是本设备同样成功，被其他设备占用返回 409 `client_mismatch`——App 据此拒绝保存。
旧服务端没有 `/api/pair` 时按 404 处理，视为未启用配对，照常保存。

之后 `POST /sync`、`GET /versions`、`GET /export` 三个写接口都要求身份一致：
请求头 `X-Jianji-Client` 与配对记录相同才放行；未配对时首个写请求自动抢占
（不带身份头的旧 App 记为 `legacy`，同样占坑），身份不一致一律 409 `client_mismatch`。
并发抢占由单行表主键（`id = 1`）+ `INSERT ... ON CONFLICT DO NOTHING` 保证只有一个成功。

`POST /api/unpair`（SYNC_KEY 鉴权）解除配对，用于 App「接管此服务器」（先 unpair 再 pair）
与重装救急；解除后首个写请求或 `/api/pair` 可重新抢占。**解除配对只删除配对行，
账本数据（快照历史与镜像）完全不受影响。** READ_KEY 只读通道
（meta/categories/transactions/stats/MCP）不参与配对——AI 查询不是同步设备。

关闭同步即解绑：App 关闭同步开关或清除配置时自动调用 `/api/unpair`（最佳努力，
断网失败不阻塞本地关闭，新设备仍可「接管」），服务器立刻可被其他设备配对。

### 换机合并

新配对设备（接管/重装后的首次推送）不与镜像整本替换，而是按 id 并集合并：
同 id 取 `updatedAtEpochMs` 较大者（平局取传入），墓碑随记录走、删除不会被复活——
服务器旧数据不丢，本机新数据并进去，响应带 `merged: true`。App 随即回拉合并版本
替换本地完成两端收敛；收敛前重复推送返回 `noop + merged`（不动库），收敛后自动
转正常整本替换。判定用内容指纹（与列表顺序、updatedAt 无关）：传入已全量则正常
落版清待办，合并结果与当前版本一致则 noop 等回拉。

## MCP 只读挂载（给 AI 助手）

同一个服务在 `/mcp` 暴露 MCP（streamable HTTP，无状态模式），把 meta / 分类 / 明细 /
统计四个只读查询包装成 MCP 工具，数据层与上表 HTTP 接口完全相同（`app/mcp_server.py`
只调 `queries.py`，统计口径只有一份）。不提供推送、导出历史版本、force 或任何写能力。

AI 客户端配置示例（URL 换成自己的反代入口）：

```json
{
  "mcpServers": {
    "jianji": {
      "url": "https://<域名>/jianji/mcp",
      "headers": { "Authorization": "Bearer <READ_KEY>" }
    }
  }
}
```

鉴权只用 `READ_KEY`；无 key、SYNC_KEY、错误 key 一律 401，与 HTTP API 响应一致。
工具入参与 HTTP 约束相同：from/to 为 epoch day（1970-01-01 为 0）且跨度 ≤ 3700 天，
pageSize ≤ 200，type 仅 EXPENSE/INCOME。

## 部署流程

已在 Linux 服务器（Docker + docker compose 插件）实测通过，适用于迁移到新服务器。

正式发布已由仓库根 `.github/workflows/release.yml` 接管：推送 `v*` tag 后自动测试、构建 APK、创建 Release，并把 `sync/` 同步到 `/srv/jianji-sync` 重建 app 容器。下面的手工步骤用于首次准备或迁移。

### 1. 准备代码与密钥

```bash
# 把 sync/ 目录放到服务器任意位置，例如 /srv/jianji-sync
cd /srv/jianji-sync
cp .env.example .env   # 没有 .env.example 时直接新建 .env
```

`.env` 填三个值，全部用 `openssl rand -hex 32` 生成：

- `SYNC_KEY`：App 写入用，不得泄露
- `READ_KEY`：AI 只读用，与 `SYNC_KEY` 必须不同
- `POSTGRES_PASSWORD`：数据库口令

`.env` 权限 `chmod 600 .env`，只留在服务器，不进 Git。

### 2. 构建启动

```bash
docker compose up -d --build
for i in 1 2 3 4 5; do
  curl -fsS http://127.0.0.1:8100/healthz && break
  sleep 3
done
# 预期 {"ok": true}
```

应用只绑定 `127.0.0.1:${SYNC_PORT:-8100}`（默认 8100），数据库不对外；容器 `restart: unless-stopped`，数据在卷 `jianji-sync-pgdata`。

compose 支持以下环境变量覆盖，可写入 `.env` 或调用时传入：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `COMPOSE_PROJECT_NAME` | `jianji-sync` | 项目名与数据卷前缀，同机多实例时必须改 |
| `SYNC_PORT` | `8100` | 宿主监听端口，冲突时修改（容器内仍是 8000，无需改） |
| `IMAGE_REPO` | `jianji-sync-app` | 镜像名/仓库前缀 |
| `IMAGE_TAG` | `local` | 镜像标签，需要版本追溯时注入 |

镜像默认 `jianji-sync-app:local`。需要按版本追溯或回滚时，构建时注入 tag（旧 tag 镜像保留在本地即可按版本回滚）：

```bash
IMAGE_TAG=$(git rev-parse --short HEAD) docker compose up -d --build
```

推送到镜像仓库时用 `IMAGE_REPO` 覆盖前缀（如 `IMAGE_REPO=registry.example.com/jianji-sync`）。

同机部署第二套实例时，同时改项目名和端口即可隔离（数据卷自动变为 `jianji-sync-b-pgdata`）：

```bash
COMPOSE_PROJECT_NAME=jianji-sync-b SYNC_PORT=8200 docker compose up -d --build
```

### 3. 反代暴露 HTTPS

App 端只允许 HTTPS。在现有反代（Caddy 或 Nginx）加一条规则，示例用 `/jianji/` 前缀（改过 `SYNC_PORT` 时，下面的目标端口同步替换）：

```caddy
# Caddyfile
handle_path /jianji/* {
    reverse_proxy 127.0.0.1:8100
}
```

```nginx
# Nginx
location /jianji/ {
    proxy_pass http://127.0.0.1:8100/;
    client_max_body_size 20m;   # 与 SNAPSHOT_MAX_BYTES 默认 20MB 一致
}
```

反代要放开请求体上限（快照默认上限 20MB），路径前缀可有可无——用独立子域名时可不加前缀。真实域名、密钥只留服务器，不进仓库。

入口层是可替换的：Tailscale serve 或任意 Nginx/Caddy 反代都等价，前提是满足三件事——HTTPS（App 只允许 HTTPS，裸 HTTP 仅本机调试可显式放开）、路径前缀正确剥离、请求体上限与 `SNAPSHOT_MAX_BYTES` 对齐。服务端只绑 `127.0.0.1:8100` 说 plain HTTP，不感知入口是 Tailscale 还是域名反代。

### 4. 部署后验证

纯单测已入库到 `sync/tests/`（CI 自动执行）；下面的服务器验证针对需要真实 PG 的 e2e 与冒烟，把本地 `dev/tests/sync/` 传到服务器（如 `/srv/jianji-sync-tests`）：

```bash
cd /srv/jianji-sync
set -a && . ./.env && set +a
img=$(docker compose images -q app)

# 服务端单元测试
docker run --rm -v /srv/jianji-sync-tests:/t:ro -w /t "$img" python -m pytest /t -q

# 集成冒烟：M1 推送链路 + M2 只读查询 + M3 MCP 挂载 + M4 设备配对（见 smoke_http.py 头注）
docker run --rm --network host -v /srv/jianji-sync-tests:/t:ro -w /t \
  -e DATABASE_URL="postgres://jianji:$POSTGRES_PASSWORD@127.0.0.1:5432/jianji" \
  -e SYNC_KEY="$SYNC_KEY" -e READ_KEY="$READ_KEY" \
  "$img" python smoke_http.py
```

冒烟会写测试数据到数据库，正式环境通过后清掉测试版本再用。若临时需要宿主机直连数据库排障，可在 compose 上加 `ports: ["127.0.0.1:55432:5432"]` 的本地映射，用完即删。

**部署验证会真实占用配对位，这是预期行为。** 服务端同一时刻只允许一台同步设备：冒烟里的首个 SYNC_KEY 写请求就会以 `legacy` 身份抢占，M4 场景还会反复配对/解绑。脚本正常跑完会主动调用 `POST /api/unpair` 归还（见收尾注释），但**中途失败、进程被中断，或用真机 App 试连后没有关闭同步**，配对记录会残留。此后正式使用该服务器的设备保存配置时会收到 409 `client_mismatch`（提示已被其他设备配对）；这不是数据损坏，在 App 弹窗里点「接管此服务器」即可解除并接管，或直接执行：

```bash
curl -fsS -X POST https://<域名>/jianji/api/unpair \
  -H "Authorization: Bearer $SYNC_KEY"
# 预期 {"unpaired": true}
```

解除配对只删配对行，快照历史与镜像数据完全不受影响。测试完成后应先执行一次 unpair（或用后即关同步触发自动解绑），再把服务器交给正式设备。

### 5. 升级与回滚

```bash
git pull                       # 或重新上传 sync/
docker compose down            # 首次从旧服务名升级时清理旧容器，避免残留容器占用 8100 端口
docker compose up -d --build   # 重新构建并重启
curl -fsS http://127.0.0.1:8100/healthz
# 回滚：切回旧代码后重复上面的流程；数据库卷不回滚
```

项目名与数据卷名默认为 `jianji-sync` / `jianji-sync-pgdata`，不随部署目录变化；可用 `COMPOSE_PROJECT_NAME` 覆盖，卷名会同步带上该项目名前缀。**从旧版 compose（无 `name:`）升级时，实际卷名带旧项目前缀（如 `jianji-sync_jianji-sync-pgdata`），需先停机把数据拷到新卷，否则会挂上空库：**

```bash
cd /srv/jianji-sync
docker rm -f jianji-sync-app jianji-sync-db   # 旧版容器名；新版为 jianji-sync-app-1 / jianji-sync-db-1
old=$(docker volume ls -q | grep '_jianji-sync-pgdata$')
echo "$old"   # 必须先确认只匹配到一个旧卷，否则手动指定
docker volume create jianji-sync-pgdata
docker run --rm -v "$old":/from -v jianji-sync-pgdata:/to alpine \
  sh -c "cd /from && tar cf - . | (cd /to && tar xf -)"
docker compose up -d --build
curl -fsS http://127.0.0.1:8100/healthz
# 核对版本数、明细数正常后再删旧卷：docker volume rm "$old"
```

全新部署可忽略本节。升级前备份数据库卷：`docker run --rm -v jianji-sync-pgdata:/data -v $PWD:/backup alpine tar czf /backup/pgdata.tgz -C /data .`

定期做恢复演练（验证备份真的可用；会重建数据卷，演练环境执行）：

```bash
docker compose down
docker volume rm jianji-sync-pgdata
docker volume create jianji-sync-pgdata
docker run --rm -v jianji-sync-pgdata:/data -v $PWD:/backup alpine \
  sh -c "cd /data && tar xzf /backup/pgdata.tgz"
docker compose up -d
curl -fsS http://127.0.0.1:8100/healthz   # 预期 {"ok": true}
```

日志与磁盘：uvicorn 访问日志只记方法与路径，不记请求体和 Authorization 头；快照正文不会进日志。磁盘占用主要看数据卷（`docker system df -v | grep jianji-sync`）与快照增长，长期运行后按存储空间评估保留版本数。
