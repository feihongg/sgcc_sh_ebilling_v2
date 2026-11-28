# v2 独立部署说明

本文描述新的 v2 Docker 服务，不修改旧版 Home Assistant、旧容器或旧 SQLite 数据库。

## 运行边界

```text
国家电网网页 -- Playwright + LLM 图片验证码 --┐
上海燃气接口 -- 本地 ddddocr 图形验证码    --+--> v2 容器 --> HA REST API
浦东威立雅接口 ----------------------------┘           |
                                                     ./data
```

Docker 构建设置 `PYTHON_IN_DOCKER=1`：

- 容器内使用标准 Playwright Chromium；
- CloakBrowser 依赖仅保留给代码的非 Docker 条件路径，不能称为容器已启用；
- SQLite、缓存和错误截图都写到 `/data`，由 Compose 独立挂载；
- 容器不监听 Web 端口，只有到 HA 和验证码 API 的出站请求。

存储边界需要特别注意：`DB_TYPE=mysql` 只切换国网的统一存储抽象层；上海燃气和浦东
威立雅当前仍直接使用 `/data/DB_NAME` 下的 SQLite 表。因此选择 MySQL 时也必须保留
v2 独立的 SQLite 文件，不能声称三类数据都会写入 MySQL。

上海供水不属于该采集容器。它是 `integrations/ha-sh-water` 子模块，需要按
[`tools/shanghai_water/README.md`](../tools/shanghai_water/README.md) 单独安装为 HA
自定义集成。

## 首次运行检查清单

1. 复制 `example.env` 为 `.env`，填入国网账号、HA 地址/令牌和视觉模型 API key。
2. 若启用上海燃气，先在主机运行 `tools/md5_password.py`，再填写 `SHRQ_PASSWORD`。
3. 若启用浦东威立雅，使用 JSON 列表填写 `PDWLY_ID`，例如 `['123456']`。
4. 确认 `HASS_URL` 从 Docker 网络可达；`localhost` 指向容器本身。
5. 使用新的 `./data` 目录。不要直接挂载旧服务的数据库；迁移前先备份并人工确认。
6. 先执行配置解析、镜像构建和 Python/Chromium 冒烟，再执行 `up -d`。

```bash
git submodule update --init --recursive
docker compose config
docker compose build --pull
docker compose run --rm sgcc_sh_ebilling_v2 \
  python -c "import sys, playwright, ddddocr; print(sys.version); print('imports ok')"
docker compose up -d
docker compose logs -f sgcc_sh_ebilling_v2
```

`docker compose run` 的命令会覆盖镜像的 `CMD`，不会修改正在运行的旧容器。

## LLM 和隐私

只有国家电网的 LLM 验证码流程需要视觉模型 API；上海燃气使用本地 OCR。`LLM_API_KEY`
可能带来按量费用，验证码图片和提示内容会发往所填 provider。不要把 key 写进 Dockerfile、
Compose、截图或 GitHub issue；不要在未阅读供应商政策前启用真实账号。

本目录不承诺真实登录成功。网站风控、验证码、账号权限、网络线路和供应商服务都可能变化。
失败时保留脱敏日志即可，不要上传手机号、户号、密码、Cookie、令牌或账单。

## 数据和停止

正常运行产生的文件包括：

- `data/homeassistant.db`：上海燃气/浦东威立雅始终需要的 SQLite；`DB_TYPE=sqlite` 时
  国网也使用它，`DB_TYPE=mysql` 时国网改写入 `MYSQL_*` 指向的数据库；
- `data/sgcc_cache.json`：HA 重启后的缓存重发；
- `data/errors/`：错误截图/诊断文件（可能含敏感页面）。

停止 v2：

```bash
docker compose stop
```

删除 v2 容器但保留数据：

```bash
docker compose down
```

不要使用 `down -v`，除非确认已备份并明确要删除 v2 的卷/数据。旧版服务不由这组
Compose 管理。
