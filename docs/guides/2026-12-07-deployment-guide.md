# Cicada 部署手册

- 作者：Claude Code（按部署与运维详细设计编写）
- 创建日期：2026-12-07
- 最后更新：2026-12-14（备份改为文件增量包）
- 状态：草稿

本手册面向自己部署 Cicada 的人，按顺序照做即可完成部署。设计依据见 [部署与运维详细设计](../design/2026-12-07-deployment-detailed-design.md)，两者不一致时以 `deploy/` 下的实际文件为准，并回头修正本手册。

适用场景：一台**中国大陆**云服务器（2 核 4 GB 以上，Ubuntu 24.04 LTS 或 Debian 12）、一个**已完成 ICP 备案**的域名，80/443 端口空闲，由 Caddy 直接对外并自动申请 HTTPS 证书。手机用 iPhone 接收提醒。

| 位置 | 内容 |
|---|---|
| `/opt/cicada` | git 仓库；所有 `docker compose` 命令都在 `/opt/cicada/deploy` 下执行 |
| `/srv/cicada/postgres` | 数据库数据 |
| `/srv/cicada/data` | 后端数据目录（容器里的 `/data`）：`files/` 上传的原文件，`tmp/` 临时文件 |
| `/srv/cicada/caddy` | 证书和 Caddy 状态（丢了会自动重新申请，不用备份） |
| `/srv/cicada/backups` | 每日备份 |

---

## 1. 服务器准备

### 1.1 安全组与域名

1. 云厂商安全组入站只放行：`80/tcp`、`443/tcp`、`443/udp`（HTTP/3），以及只对自己 IP 开放的 SSH 端口。
2. 域名 A 记录指向服务器公网 IP。确认域名备案已生效，否则云厂商会拦截 80/443 上的网站访问，证书也申请不下来。
3. SSH 只允许密钥登录：`/etc/ssh/sshd_config` 里设 `PasswordAuthentication no`、`PermitRootLogin no`，然后 `sudo systemctl restart ssh`（先确认自己的密钥能登录，再改）。
4. 开启自动安全更新：`sudo apt install -y unattended-upgrades && sudo dpkg-reconfigure -plow unattended-upgrades`。

### 1.2 运维账号

日常操作和定时备份都用单独的 `deploy` 账号：

```bash
sudo adduser --disabled-password --gecos "" deploy
sudo mkdir -p /home/deploy/.ssh
sudo cp ~/.ssh/authorized_keys /home/deploy/.ssh/
sudo chown -R deploy:deploy /home/deploy/.ssh && sudo chmod 700 /home/deploy/.ssh
```

`deploy` 稍后加入 `docker` 组。加入 docker 组等同于拥有 root 权限，这个账号的私钥要和 root 一样保管。

### 1.3 安装 Docker（用阿里云的 Docker 软件源）

`download.docker.com` 在大陆访问慢，改用阿里云镜像的 Docker CE 软件源。以 Ubuntu 为例（Debian 把两处 `ubuntu` 换成 `debian`）：

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://mirrors.aliyun.com/docker-ce/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://mirrors.aliyun.com/docker-ce/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker deploy
```

确认版本：`docker version` 的 Server 在 23 以上，`docker compose version` 是 v2。`docker-buildx-plugin` 必须装：镜像构建用到了 BuildKit 的缓存挂载。

### 1.4 Docker Hub 镜像加速

Docker Hub 在大陆拉不动。本项目有两层处理，第一层已经足够：

1. **`.env` 里的镜像前缀**（第 2 节）：`DOCKERHUB_PREFIX=docker.m.daocloud.io/`，构建用的基础镜像（python、node、caddy）和数据库镜像（pgvector）都会从这个前缀拉取。
2. **（可选）Docker 守护进程的镜像加速**：让服务器上其它 `docker pull` 也走加速。写入 `/etc/docker/daemon.json`（有云厂商提供的加速地址时优先用它）：

   ```json
   {
     "registry-mirrors": ["https://docker.m.daocloud.io"]
   }
   ```

   然后 `sudo systemctl restart docker`。

公共加速服务偶尔会限流或下线。拉镜像报错时，换成云厂商的加速地址（同时改 `DOCKERHUB_PREFIX` 或 `daemon.json`），或在别处构建后推到云厂商的私有镜像仓库再拉取。

### 1.5 数据目录

```bash
sudo mkdir -p /srv/cicada/{postgres,data/files,caddy/data,caddy/config,backups}
# 后端容器以 UID 10001 运行，整个 data/ 都要给它写权限（files/ 和 tmp/ 在同一个目录下，保证改名是原子的）
sudo chown -R 10001:10001 /srv/cicada/data
sudo chown deploy:deploy /srv/cicada/backups
```

以下步骤都以 `deploy` 身份执行：`sudo -iu deploy`。

---

## 2. 拉代码、填 `.env`

```bash
sudo mkdir -p /opt/cicada && sudo chown deploy:deploy /opt/cicada
git clone <仓库地址> /opt/cicada
cd /opt/cicada/deploy
cp .env.example .env && chmod 600 .env
openssl rand -hex 24          # 复制输出，填进 POSTGRES_PASSWORD
vi .env
```

`.env` 里逐项填写（注释单独成行，值里不要有空格和引号）：

| 变量 | 填什么 | 必填 |
|---|---|---|
| `CICADA_DOMAIN` | 已备案的域名，如 `brain.example.com`（不带 `https://`） | 是 |
| `ACME_EMAIL` | 自己的邮箱，证书异常时 Let's Encrypt 会发通知 | 是 |
| `CICADA_DATA_ROOT` | 保持 `/srv/cicada` | 有默认值 |
| `CICADA_VERSION` | 保持 `latest`；`upgrade.sh` 会自动改成 git 短提交号 | 有默认值 |
| `DOCKERHUB_PREFIX`、`PYPI_INDEX_URL`、`NPM_REGISTRY`、`APT_MIRROR` | 大陆服务器保持样例里的镜像源；服务器在海外时全部清空 | 否 |
| `POSTGRES_PASSWORD` | 上面 `openssl rand -hex 24` 的输出 | 是 |
| `CICADA_JWT_SECRET` | 留空：首次启动自动生成并存进数据库 | 否 |
| `CICADA_MODELS_CONFIG` | 保持 `config/models.yaml`（即仓库里的 `backend/config/models.yaml`）；还没拿到模型服务的密钥时，可以先填 `config/models.fake.yaml` 试运行（模拟回答，不联网，见第 3.4 节） | 有默认值 |
| `CICADA_VAPID_SUBJECT` | `mailto:自己的邮箱` | 是 |
| `DEEPSEEK_API_KEY` | DeepSeek 开放平台的 API Key | 是 |
| `VENUS_API_KEY` | 讯飞 Venus 模型网关的 API Key（向量化用，模型 `qwen/text-embedding-v4`） | 是 |
| `VOLC_ASR_API_KEY` | 火山引擎豆包语音的 API Key（语音转写用，模型 `seed-asr-realtime-2.0`「流式语音识别模型 2.0」，按量 1 元/小时；在豆包语音控制台开通「流式语音识别 2.0」并在 API Key 管理页面创建） | 是 |
| `ARK_API_KEY`、`VOLC_ASR_APP_ID`、`VOLC_ASR_ACCESS_TOKEN` | 备选：改用火山方舟 `doubao-seed-2-0-mini` 或火山引擎旧版控制台「录音文件识别（极速版）」时才填，同时要在 `models.yaml` 里启用对应 provider 并把 `asr` 角色指过去 | 否 |
| `CICADA_AGENT_WEB_SEARCH_ENABLED` | 问答能否联网搜索，默认 `true`。联网搜索调用 DeepSeek Search API，用的就是 `DEEPSEEK_API_KEY`（约 0.75 美元 / 千次，失败和空结果不计费） | 否 |
| `BACKUP_*`、`DISK_ALERT_PERCENT` | 见第 6 节，先保持默认 | 否 |

模型配置在仓库的 `backend/config/models.yaml`，Compose 把它只读挂进容器；启动前确认这个文件存在（不存在时 Docker 会在那个位置建一个空目录，后端启动失败）。

检查配置能否解析：

```bash
docker compose config --quiet && echo OK
```

---

## 3. 首次启动

```bash
cd /opt/cicada/deploy
docker compose build          # 第一次构建要几分钟：下载基础镜像、Python 和 npm 依赖、ffmpeg
docker compose up -d
docker compose ps
```

`docker compose ps` 的预期结果：

| 服务 | 状态 |
|---|---|
| `db` | running (healthy) |
| `migrate` | Exited (0) |
| `api` | running (healthy) |
| `worker` | running (healthy) |
| `caddy` | running |

启动顺序是 db 健康 → migrate 跑完 → api、worker 启动 → api 健康后 caddy 启动，所以 caddy 要等一两分钟才出现。没有按预期启动时看日志：

```bash
docker compose logs migrate           # 迁移失败
docker compose logs -f api worker     # 启动报错，如缺少环境变量、模型配置不对
docker compose logs caddy             # 证书申请失败：检查域名解析、备案、安全组 80/443
```

### 3.1 数据库迁移

迁移**不需要手动执行**：每次 `docker compose up -d` 都会先运行一次 `migrate` 容器（`cicada migrate`，即 `alembic upgrade heads`），没有新迁移时立即退出；api 和 worker 等它成功后才启动，自己不跑迁移。需要单独重跑时：

```bash
docker compose run --rm migrate
```

### 3.2 设置登录密码

密码只能在服务器上用命令行设置（至少 12 位，输入不显示）：

```bash
docker compose exec api cicada set-password
```

设置之前网页登录会提示「还没有设置密码」。以后改密码用同一条命令，改完所有已登录的设备都会退出。手机丢了但不想改密码时，用 `docker compose exec api cicada revoke-sessions` 让所有设备退出登录。

### 3.3 电脑上确认

浏览器打开 `https://<域名>`，用刚设的密码登录，在「记」里记一条文字、在「问」里问一句，确认回答是逐字出现的。

### 3.4 （可选）先用模拟模型试运行

模型服务的密钥还没准备好时，可以先把整套服务跑起来，确认域名、证书、登录、推送都没问题：`.env` 里设 `CICADA_MODELS_CONFIG=config/models.fake.yaml`（镜像里自带这个文件），各模型密钥留空，`docker compose up -d`。这时记录的标题、摘要和问答回答都是模拟内容。拿到密钥后改回 `config/models.yaml`、填好密钥，执行 `docker compose up -d` 让 api、worker 重建，再用 `docker compose exec api cicada check-models` 确认各模型都能调通。

---

## 4. iPhone：添加到主屏幕并开启推送

要求 iOS 16.4 及以上。**必须从主屏幕图标打开**才有推送权限，在 Safari 标签页里打开时「开启推送」按钮是灰的。

1. 用 **Safari** 打开 `https://<域名>`（其它浏览器不行）。
2. 点底部「分享」按钮 →「添加到主屏幕」→「添加」。
3. 回到主屏幕，点 Cicada 图标打开，登录。
4. 底部切到「我」→ 推送通知 →「开启」→ 系统弹窗选「允许」。
5. 点「发送测试推送」，几秒内应收到一条「测试推送」通知。

收不到时依次检查：iPhone 设置 → 通知 → Cicada 是否允许通知；专注模式是否屏蔽；`docker compose logs worker api | grep -i push` 里有没有发送失败。

> 安卓手机在大陆网络下连不上 Google 的推送服务（FCM），收不到推送；Phase 0 不做备用提醒渠道。

### 4.1 从服务器测试推送

运维告警也走推送。在服务器上给自己发一条，确认告警通道正常：

```bash
docker compose exec api cicada notify --title "测试告警" --body "来自服务器的测试"
```

还没有设备开启推送时，这条命令会提示「没有已订阅推送的设备」并以非零状态退出，先按上面的步骤在手机上开启推送。

最后做一次端到端检查：在「提醒」里建一条 2 分钟后的提醒，确认手机按时收到；再录一段语音、上传一张图片，确认加工正常（`docker compose logs worker`）。

---

## 5. 外部探活

服务器内部的告警依赖 api 活着，所以再加一个外部探活：用云厂商的拨测或任意在线监控服务，每 5 分钟请求 `https://<域名>/api/v1/health/ready`，失败时发短信或邮件；同时开启证书到期检查，Caddy 自动续期失败时能提前发现。

---

## 6. 备份与恢复

每天北京时间 03:30 由宿主机的 systemd timer 运行 `deploy/scripts/backup.sh`：导出数据库 → 把上次备份之后新增的上传文件打成增量包 → 复制 `models.yaml` →（开启加密时）连同 `.env` 一起打包加密 → 删除 14 天前的本地备份 →（可选）同步到对象存储、复制到 `BACKUP_COPY_DIR` → 写入「最近一次备份」时间 → 检查磁盘。

备份目录里有两种文件：

| 文件 | 内容 | 保留 |
|---|---|---|
| `cicada-<时间>.tar.gz[.age]` | 数据库、`models.yaml`、（加密时）`.env` | `BACKUP_RETENTION_DAYS` 天 |
| `files-<时间>.tar[.age]` | 这一次新增的上传文件（文件按 sha256 存放，写入后不变；已经打过包的记在 `files-manifest.txt`） | 一直保留，恢复时要全部用到 |

照片原图多了以后，每天全量打包会很快占满磁盘，所以文件只做增量（2026-12-14 起）。之前的旧包自带全部文件，恢复脚本两种都认。不要单独删 `files-*` 增量包；确实要清理时，删掉 `files-manifest.txt` 和全部 `files-*`，下一次备份会重新打一个全量包。

### 6.1 开启备份加密（强烈建议）

在**自己的电脑**上生成密钥（macOS 用 `brew install age`）：

```bash
age-keygen -o cicada-backup.key
# 输出里的 "Public key: age1..." 就是公钥
```

- 私钥文件 `cicada-backup.key` 存进密码管理器，**不要放到服务器上**。没有私钥就无法恢复加密备份。
- 公钥填进服务器 `deploy/.env` 的 `BACKUP_AGE_RECIPIENT`。
- 服务器上安装 age：`sudo apt install -y age`。

不加密时备份里不含 `.env`，也不会同步到异地。

### 6.2 异地备份（可选）

用 rclone 同步到对象存储（如阿里云 OSS）：

```bash
sudo apt install -y rclone
rclone config            # 以 deploy 身份执行：新建远端，类型选 s3，provider 选 Alibaba，填 AccessKey
chmod 600 ~/.config/rclone/rclone.conf
```

在 `.env` 里填 `BACKUP_RCLONE_REMOTE=<远端名>:<bucket>/cicada`。对象存储里保留 `BACKUP_REMOTE_RETENTION_DAYS` 天（默认 30）。

### 6.3 安装定时备份和看门狗

```bash
cd /opt/cicada/deploy
sudo cp systemd/cicada-backup.service systemd/cicada-backup.timer \
        systemd/cicada-alert@.service systemd/cicada-watchdog.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cicada-backup.timer cicada-watchdog.service
systemctl list-timers cicada-backup.timer       # 确认下次执行时间
sudo systemctl start cicada-backup.service      # 立刻跑一次
journalctl -u cicada-backup.service -n 50       # 看结果，最后一行是「备份完成：…」
ls -lh /srv/cicada/backups
```

单元文件里写死了 `/opt/cicada` 和账号 `deploy`，路径或账号不同时先改单元文件再复制。

- **备份失败**：systemd 触发 `cicada-alert@.service`，手机收到「运维告警」推送。
- **磁盘使用超过 `DISK_ALERT_PERCENT`（默认 80%）**：每天备份结束时检查，超了推送告警；也可以随时手动检查：`./scripts/check-disk.sh`。
- **看门狗**：容器健康检查失败（unhealthy）时自动重启它并推送告警。Docker 自己不会重启 unhealthy 的容器。日志：`journalctl -u cicada-watchdog -f`。

### 6.4 恢复演练（每月一次）

演练把备份恢复到一个临时数据库容器里，打印记录数、分块数、提醒数、最新记录时间和文件数，不碰线上数据。加密备份需要私钥，演练时临时上传，用完删除：

```bash
# 在自己电脑上：scp cicada-backup.key deploy@<服务器>:~/
cd /opt/cicada/deploy
AGE_IDENTITY=~/cicada-backup.key ./scripts/restore.sh "$(ls -t /srv/cicada/backups/cicada-* | head -1)" --drill
shred -u ~/cicada-backup.key
```

看数字是否合理（记录数和平时差不多、最新记录时间是昨天或今天）。

### 6.5 覆盖恢复（数据出问题时）

会停掉 caddy、api、worker，用备份覆盖当前数据库和文件，旧的文件目录改名保留：

```bash
cd /opt/cicada/deploy
sudo -E AGE_IDENTITY=/home/deploy/cicada-backup.key ./scripts/restore.sh /srv/cicada/backups/<备份文件>
# 输入 yes 确认；完成后检查无误，再删除 /srv/cicada/data/files.old.* 和 deploy/restored-*
```

备份里的 `models.yaml` 和 `.env` 不会自动覆盖，而是放到 `deploy/restored-models.yaml`、`deploy/restored-env`，需要时手动对比。

### 6.6 换服务器恢复

1. 新服务器按第 1 节准备好，并拉好代码（第 2 节的 `git clone`）；把要恢复的备份文件（本地留存的或对象存储里的）和私钥复制到新服务器。
2. 用备份里的 `env` 作为 `.env`（加密备份需要私钥）：

   ```bash
   cd /opt/cicada/deploy
   age -d -i ~/cicada-backup.key <备份文件>.tar.gz.age | tar -xzO ./env > .env && chmod 600 .env
   ```

   域名或服务器路径变了的话，改 `.env` 里对应的项。
3. `docker compose build && docker compose up -d db`
4. `sudo -E AGE_IDENTITY=~deploy/cicada-backup.key ./scripts/restore.sh <备份文件>`（会自动启动全部服务）。
5. 改域名解析到新服务器，删除服务器上的私钥。

登录密钥和推送密钥都在数据库里，恢复后已登录的设备和推送订阅继续有效（`.env` 里指定了 `CICADA_JWT_SECRET` 时以它为准）。

---

## 7. 升级与回滚

### 7.1 升级

```bash
cd /opt/cicada/deploy
./scripts/upgrade.sh
```

脚本依次：备份 → `git pull --ff-only` → 把 `.env` 的 `CICADA_VERSION` 改成新的 git 短提交号 → 构建新镜像（同时拉取基础镜像的安全更新）→ `docker compose up -d`（先迁移，再用新镜像重建 api、worker、caddy）。每次升级的前后版本记在 `deploy/.release-history`。

长时间没有新代码时，也每月跑一次 `upgrade.sh`，获得基础镜像的安全更新。

### 7.2 回滚

```bash
cat .release-history                # 找到上一个版本标签
./scripts/rollback.sh <旧标签>
```

回滚只换回旧镜像，不回退数据库。如果那次升级带了数据库迁移，旧代码认不出新的迁移版本，migrate 会失败、api 和 worker 不会启动；这时用第 6.5 节恢复 `upgrade.sh` 在升级前自动做的那份备份（备份目录里升级时间之前最新的一份）。

旧镜像保留最近 5 个版本即可：

```bash
docker image ls cicada-backend
docker image rm cicada-backend:<标签> cicada-web:<标签>
```

---

## 8. 日常运维

以下命令都在 `/opt/cicada/deploy` 下执行。

| 要做的事 | 命令 |
|---|---|
| 看状态 | `docker compose ps` |
| 看日志 | `docker compose logs -f api worker`；最近一小时：`docker compose logs --since 1h worker` |
| 按请求 id 查日志 | `docker compose logs --no-log-prefix api \| jq -c 'select(.request_id=="<id>")'` |
| 重启某个服务 | `docker compose restart worker` |
| 改了 `backend/config/models.yaml` | `docker compose up -d --force-recreate api worker` |
| 检查模型配置能否调通 | `docker compose exec api cicada check-models` |
| 改了 `Caddyfile` | `docker compose restart caddy` |
| 改了 `.env` | `docker compose up -d`（变化的容器会重建） |
| 进数据库 | `docker compose exec db psql -U cicada -d cicada` |
| 重设密码 | `docker compose exec api cicada set-password` |
| 让所有设备退出登录 | `docker compose exec api cicada revoke-sessions` |
| 查看失败的任务 / 重试 | `docker compose exec api cicada jobs list --status failed`；`docker compose exec api cicada jobs retry --all-failed` |
| 给自己发一条推送 | `docker compose exec api cicada notify --title 标题 --body 内容` |
| 手动备份 | `./scripts/backup.sh` |
| 检查磁盘 | `./scripts/check-disk.sh` |
| 恢复演练 | `AGE_IDENTITY=~/cicada-backup.key ./scripts/restore.sh <文件> --drill` |
| 升级 / 回滚 | `./scripts/upgrade.sh` / `./scripts/rollback.sh <标签>` |
| 换嵌入模型后重算向量 | `docker compose exec api cicada reindex` |
| 备份、看门狗的日志 | `journalctl -u cicada-backup.service`、`journalctl -u cicada-watchdog -f` |

**磁盘紧张时**：先把 `BACKUP_RETENTION_DAYS` 调小并开启异地备份；再清理旧镜像（`docker image prune`）和构建缓存（`docker builder prune`）。容器日志已经限制为每个容器最多 5 个 10 MB 的文件。

**注意**：不要给 db、api、worker 加 `ports:`。Docker 映射的端口会绕过 ufw 防火墙规则，数据库一旦映射端口就直接暴露在公网上。

---

## 9. 上线检查清单

- [ ] `docker compose ps`：migrate `Exited (0)`，db、api、worker healthy，caddy running。
- [ ] `curl -I https://<域名>`：证书有效；有 `Strict-Transport-Security`、`Content-Security-Policy`、`X-Frame-Options` 等安全头；没有 `Server` 头。
- [ ] 下载一个原文件，响应的 CSP 是 `default-src 'none'; sandbox`。
- [ ] 在「问」页面提问，回答逐字出现。
- [ ] 上传超过 50 MB 的文件被拒绝。
- [ ] iPhone 收到测试推送和一条真实提醒；`cicada notify` 的告警也能收到。
- [ ] 备份 timer 已启用，手动备份成功，恢复演练的数字合理。
- [ ] 看门狗服务在运行（`systemctl status cicada-watchdog`）；外部探活已配置。
- [ ] 从公网扫描端口，只开放 80、443（以及限 IP 的 SSH）。

---

## 10. 常见问题（首次部署时实际遇到过的）

| 现象 | 原因 | 处理 |
|---|---|---|
| 构建时拉基础镜像 502，或 `docker compose up` 报 `unable to insert jump to DOCKER-ISOLATION-STAGE-1`、容器里连不上外网（`EHOSTUNREACH`） | 宿主机上 Docker 的 iptables 规则被破坏（例如 Docker 降过版本，规则里残留新版的链名） | `systemctl restart docker` 让 Docker 重建自己的规则（`live-restore` 开着时已有容器不会停）；验证：`docker network create t && docker run --rm --network t <镜像> <访问外网的命令>` |
| `docker.m.daocloud.io` 持续 502 | 镜像代理不稳定 | `.env` 里把 `DOCKERHUB_PREFIX` 换成另一个可用的代理，例如 `docker.1ms.run/`，再 `docker compose build` |
| 前端构建卡在 `pnpm install`，`ConnectTimeoutError`，地址是 npm 镜像 | 宿主机优先解析到 IPv6，而构建容器没有 IPv6；或者容器网络本身不通（见第一行） | 先排除第一行；仍然不行就换一个 npm 源。注意华为云 npm 源的 pnpm 包信息 corepack 不认（`does not have a valid tarball`），用 `https://registry.npmmirror.com` |
| api 反复重启，日志 `PermissionError: [Errno 13] Permission denied: '/data/files'` | 数据目录属主不对 | 按 1.5 节建目录并 `chown -R 10001:10001 /srv/cicada/data` |
| 用 IP 访问 HTTPS 时 TLS 握手报 `internal error` | 客户端访问 IP 时不带 SNI | Caddyfile 已设置 `default_sni`；正式使用请配置域名 |
| 服务器上没有 `deploy` 账号、直接用 root 部署 | systemd 单元里写死了 `User=deploy` | 复制单元文件时把 `User=deploy` 改成实际账号，例如 `sed 's/^User=deploy$/User=root/'` |

---

## 11. 部署在家里的 Windows 11 电脑（Cloudflare Tunnel）

数据放在家里、电脑没有公网 IP 时用这种方式。整体结构：

```
iPhone ──HTTPS──► Cloudflare ──Tunnel──► 家里 Win11 / WSL2 Ubuntu / Docker：cloudflared → caddy:80 → api、worker、db
运维（SSH）──Tailscale──► Win11 OpenSSH ──► wsl
```

### 11.1 Windows 侧（管理员 PowerShell）

1. 开启 OpenSSH 服务端并设为开机自启，加入运维公钥（管理员账号的公钥放 `C:\ProgramData\ssh\administrators_authorized_keys`，并用 `icacls` 去掉继承、只留 Administrators 和 SYSTEM）。
2. 安装 Tailscale 并登录，运维机器登录同一个账号，之后通过 Tailscale 地址 SSH 进来。
3. 电源：`powercfg /change standby-timeout-ac 0`、`powercfg /change hibernate-timeout-ac 0`；Windows 更新设置好「活动时间」，避免半夜自动重启。
4. 安装 WSL2 + Ubuntu 24.04：`wsl --install -d Ubuntu-24.04`（第一次装 WSL 需要重启）。
   - 想装到 D 盘：先 `wsl --install --no-distribution`，再下载 Ubuntu 的 WSL rootfs（`ubuntu-noble-wsl-amd64-24.04lts.rootfs.tar.gz`），用 `wsl --import Ubuntu-24.04 D:\WSL\Ubuntu-24.04 <rootfs 路径> --version 2` 导入。
   - 微软的下载地址在国内经常失败：到 GitHub 的 microsoft/WSL Releases 页面下载 `wsl.<版本>.x64.msi`，`msiexec /i` 安装（核对 SHA256）。
5. `%UserProfile%\.wslconfig` 里关闭两种空闲自动关机（只写 ASCII，Windows PowerShell 5 会把无 BOM 的中文按本地编码读乱）：

   ```ini
   [general]
   # 没有 Windows 进程在用时也不停止发行版（缺了它，SSH 断开后 WSL 和 Docker 会被一起停掉）
   instanceIdleTimeout=-1

   [wsl2]
   vmIdleTimeout=-1
   memory=12GB
   swapFile=D:\\WSL\\swap.vhdx
   ```

6. 计划任务：开机时（不需要登录）运行 `wsl.exe -d Ubuntu-24.04 -u root -- sleep infinity`，让 WSL 和里面的 Docker 一直在运行：

   ```powershell
   $action    = New-ScheduledTaskAction -Execute "C:\Windows\System32\wsl.exe" -Argument "-d Ubuntu-24.04 -u root -- sleep infinity"
   $trigger   = New-ScheduledTaskTrigger -AtStartup
   # 用 WindowsIdentity 取账号名；"$env:USERDOMAIN\$env:USERNAME" 在微软账号登录的电脑上会报「帐户名与安全标识间无任何映射」
   $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType S4U -RunLevel Highest
   $settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
   Register-ScheduledTask -TaskName "Cicada WSL" -Action $action -Trigger $trigger -Principal $principal -Settings $settings
   ```

### 11.2 WSL 里的 Ubuntu（root）

1. `/etc/wsl.conf` 开启 systemd：

   ```ini
   [boot]
   systemd=true
   ```

   然后在 Windows 里 `wsl --shutdown` 再启动一次。
2. 按第 1 节安装 Docker Engine、配置镜像加速，建数据目录并 `chown -R 10001:10001 /srv/cicada/data`。家用宽带访问阿里云镜像站可能返回 403，换南京大学镜像 `mirror.nju.edu.cn`（Ubuntu 软件源、`docker-ce` 软件源和 `.env` 里的 `APT_MIRROR`、`PYPI_INDEX_URL` 都可以用它）；Docker Hub 前缀先逐个试 `docker pull <前缀>/library/alpine:3`，选能用的填进 `DOCKERHUB_PREFIX`。
3. 按第 2 节拉代码、填 `.env`。另外设置：

   ```bash
   CICADA_DOMAIN=cicada.example.com            # Cloudflare 上的公网域名
   CICADA_VAPID_SUBJECT=https://cicada.example.com
   CLOUDFLARE_TUNNEL_TOKEN=eyJ...
   # 让所有 docker compose 命令（包括 upgrade.sh、备份、systemd 单元）自动叠加 Tunnel 配置
   COMPOSE_FILE=docker-compose.yml:docker-compose.tunnel.yml
   ```

   一定要设 `COMPOSE_FILE`：不设的话，任何一次不带 `-f docker-compose.tunnel.yml` 的 `docker compose up`（例如 `upgrade.sh`）都会把 caddy 切回直连 HTTPS 模式、去掉 cloudflared，网站随之打不开。

### 11.3 Cloudflare 侧

1. 域名托管到 Cloudflare（免费套餐即可）。
2. Zero Trust → Networks → Tunnels → Create a tunnel（Cloudflared），复制 Token 填到 `.env`。
3. 这个 Tunnel 的 Public Hostname：`<CICADA_DOMAIN>` → `HTTP` → `caddy:80`。

### 11.4 启动

```bash
cd /opt/cicada/deploy
docker compose up -d        # .env 里的 COMPOSE_FILE 已经带上 docker-compose.tunnel.yml
docker compose logs cloudflared | grep "Registered tunnel connection"   # 应有 4 条
docker compose exec api cicada set-password
```

Tunnel 模式下 Caddy 不占用宿主机端口，只在 Docker 内网提供 HTTP（`Caddyfile.tunnel`），站点配置与正常模式共用 `cicada-site.caddy`；真实客户端 IP 从 `Cf-Connecting-Ip` 读取，登录限流照常生效。

备份和看门狗按第 6 节安装 systemd 单元；WSL 里直接用 root，把单元里的 `User=deploy` 改成 `User=root`。备份默认在 `/srv/cicada/backups`，也就是 WSL 的虚拟磁盘里，建议再复制一份到 Windows 磁盘（`.env` 里设 `BACKUP_COPY_DIR=/mnt/d/CicadaBackups`）或异地。注意 Windows 的各个盘符可能是同一块硬盘上的分区，防不了硬盘损坏。

不需要登录 Windows 也能在 Windows 的 PowerShell 里管理（例如改密码）：

```powershell
wsl -d Ubuntu-24.04 -u root --cd /opt/cicada/deploy -- docker compose exec api cicada set-password
```

注意：免费版 Cloudflare 在国内走境外节点，延迟约 150–300 ms，偶有不稳定；传输经过 Cloudflare（它负责 TLS），数据本身仍存在家里。
