# sgcc_sh_ebilling_v2

这是一个与旧版独立运行的 v2 部署目录，目标是把国家电网、上海燃气和
浦东威立雅的数据推送到 Home Assistant。它参考了
[PR #2](https://github.com/xudingjun3131/sgcc_shgas_veolia/pull/2) 的
Playwright、验证码和存储架构，但不修改原仓库，也不复用旧版容器、镜像或数据目录。

## 重要说明

原作者仓库是
[xudingjun3131/sgcc_shgas_veolia](https://github.com/xudingjun3131/sgcc_shgas_veolia)，
它从 [ARC-MX/sgcc_electricity_new](https://github.com/ARC-MX/sgcc_electricity_new)
克隆并进行二次开发；原先只有国家电网数据，后续才加入上海燃气和浦东威立雅水费数据。
本 v2 是在保留作者来源和 `LICENSE` 的前提下进行的独立复刻/三次开发。

本版本已修复：上海燃气 `PD` 公司代码写死、多户号结果错位、Home Assistant
费用与用量对应错误、HA 请求格式和错误处理，以及 Python 3.9 镜像升级问题。实际
登录依赖外部网站、验证码和账号状态；本次尚未验证真实账号登录。请先在
测试数据目录中完成构建和模块冒烟，再决定是否启用真实账号。

本次已在 ARM64 主机上完成 Python 3.12 镜像构建、依赖检查、核心模块及燃气 OCR
初始化、燃气入口配置和离线 Playwright 浏览器启动检查；67 项离线回归测试通过。
这些测试未访问真实水电燃账户，也不保证后续网站接口或风控策略不变。

仓库不包含密码、令牌或 `.env`；下方展示截图由用户提供，包含账单示例数据。原项目中的支付宝/微信打赏码、邀请码
和相关展示内容也不复制到本 v2 文档。上海燃气密码请使用仓库内的本地工具计算，不要
把密码提交给在线计算网站。

## 界面展示

以下为家庭能源数据的展示示例。Grafana 仪表盘和微信小程序需要另行配置或开发，本仓库不会自动生成这些界面。

### 上海燃气 Grafana 仪表盘

![上海燃气 Grafana 仪表盘](docs/images/grafana-gas.jpg)

### 国家电网 Grafana 仪表盘

![国家电网 Grafana 仪表盘](docs/images/grafana-electricity.jpg)

### 微信小程序展示

![家庭能源微信小程序](docs/images/wechat-mini-program.jpg)

## 2026-11-29 审查修复

- 上海燃气按每个户号返回的 `companyCode` 查询，不再默认使用 `PD`；接口未提供公司代码时跳过该户并提示。燃气和浦东威立雅账单按账期选择，最新账单字段缺失时保留空值，避免回退成旧账单；水费总额优先使用接口提供的 `SUMPAY`。
- 修复国网月度用量与费用缺失时错误显示月份、账期排序和跨年保存年份错误；多户切换无法确认时不推送，以防串户。国网户号末四位冲突时会停止推送并提示，避免覆盖旧实体。
- 修复部分请求缺少超时、失败误报成功、Home Assistant Supervisor 鉴权、燃气定时任务异常及缓存恢复后辅助数据不刷新的问题；验证码结果不完整时不再提交。
- `DATA_RETENTION_DAYS` 控制已保存记录的保留天数，`DAILY_FETCH_DAYS` 控制国网每日查询天数。若账号允许查询 30 天，需要将后者也设为 30。
- 燃气/水费户号中含特殊字符时，历史数据库表名可能与新版本不同；旧表不会自动迁移。多个清洗后同名的户号也会使用新的带稳定后缀实体，已有自动化需要核对。
- 离线测试使用模拟数据，未验证真实国网、燃气、水费账号或变动中的页面接口；保险等非燃气费用尚未实现自动剔除。

## 数据源和运行方式

容器中使用标准 Playwright Chromium 完成国网页面操作，国网图片验证码会发送到你配置的
OpenAI 兼容多模态 API，由 LLM 返回识别结果。API key 可能产生费用，图片/验证码也会
离开本机发送给对应供应商；请自行阅读供应商的计费、数据留存和隐私政策。不同 provider
的模型名称、接口地址和收费方式不同，本文不保证某个 provider 永远可用。

上海燃气接口仍使用本地 `ddddocr` 处理其图形验证码；这部分不是 LLM 识别。浦东威立雅
使用其 HTTP 接口。三类数据分别失败时应由程序记录日志，不应把一个数据源的失败误报成
所有数据源成功。

上海燃气账单金额取自接口的账单金额字段，尚未实现对保险费等其他费用的自动识别和剔除；
请与官方账单核对口径。

Dockerfile 设置 `PYTHON_IN_DOCKER=1`，所以容器内明确使用标准 Playwright；虽然依赖中
保留了 CloakBrowser，非 Docker 的本机运行路径才可能按脚本条件尝试它。不要在文档中把
容器描述成已使用 CloakBrowser。

上海供水是独立的 Home Assistant 自定义集成，不由这个采集容器自动加载。仓库保留
`integrations/ha-sh-water` 子模块和安装桥接说明，见
[`tools/shanghai_water/README.md`](tools/shanghai_water/README.md)。它应单独安装到 HA
配置目录，不能把采集容器的 `/data` 当作 HA 配置目录。

## 快速部署

下面命令在新目录中执行。请使用全新的 `./data`，不要把旧版目录直接挂载进来。

```bash
git clone https://github.com/feihongg/sgcc_sh_ebilling_v2.git
cd sgcc_sh_ebilling_v2
git submodule update --init --recursive
cp example.env .env
# 编辑 .env，填入真实配置；不要提交 .env
mkdir -p data
docker compose config
docker compose build --pull
docker compose up -d
docker compose logs -f sgcc_sh_ebilling_v2
```

PowerShell 可用：

```powershell
Copy-Item .\example.env .\.env
New-Item -ItemType Directory -Force .\data | Out-Null
docker compose config
docker compose build --pull
docker compose up -d
docker compose logs -f sgcc_sh_ebilling_v2
```

Compose 只创建名为 `sgcc_sh_ebilling_v2` 的服务，不发布任何端口；它通过 HA 的 REST
API 出站更新实体。因此 `HASS_URL` 不能填容器内的 `localhost`，应填写 HA 在局域网中
可访问的地址，例如 `http://homeassistant.local:8123/`，并提供 HA 长期令牌。v2 使用
`sgcc_sh_ebilling_v2:python312` 镜像和自己的 `./data:/data`，不会与旧版端口、容器或
SQLite 文件冲突。

## 配置要点

`example.env` 是唯一的公开模板。至少需要填写：

- `PHONE_NUMBER`、`PASSWORD`：国家电网账号；
- `HASS_URL`、`HASS_TOKEN`：HA 地址和长期令牌；
- `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`：支持图片输入的多模态模型；
- 若启用上海燃气，填写 `SHRQ_PHONE_NUMBER` 和本地生成的 `SHRQ_PASSWORD`；
- 若启用浦东威立雅，填写 JSON 列表形式的 `PDWLY_ID`。

国家电网默认 `DATA_RETENTION_DAYS=7`。只有接口/账号确实支持 30 天查询时，才在 `.env`
中改为 `30`；改值不会凭空补回接口没有提供的历史数据。默认 `DB_TYPE=sqlite` 时，
国网、上海燃气和浦东威立雅都会使用 v2 的 `data/homeassistant.db`。如果设置
`DB_TYPE=mysql`，只有国网的统一存储层使用 `MYSQL_*`；上海燃气和浦东威立雅仍通过
`/data/DB_NAME` 使用 SQLite，这是当前代码的数据边界，并不是全部数据都写入 MySQL。
因此无论选择哪种 `DB_TYPE` 都要保留独立的 `data/homeassistant.db`，并先在测试环境
确认表结构；不要将旧版数据库未经备份直接复用。

## 上海燃气密码（本地计算）

仓库保留原项目已批准的本地工具 `tools/md5_password.py`。它从隐藏输入读取原始密码，
只在本机计算接口要求的 MD5，不联网、不写文件、不接受命令行密码参数：

```bash
python3 tools/md5_password.py
```

Windows：

```powershell
py .\tools\md5_password.py
```

把输出的 32 位小写摘要手动填入 `.env` 的 `SHRQ_PASSWORD`。MD5 在这里仅用于兼容燃气
接口，不是新的密码存储方案；请继续保护原始密码和 `.env`。

## Home Assistant 实体（预期命名）

首次成功抓取后，在 HA 的“开发者工具 → 状态”中确认实际实体。多户号时，程序会为
同类实体追加户号后缀；以日志和 HA 实际返回为准，不要仅凭模板猜测值。

| 实体 | 语义 | 单位 |
| --- | --- | --- |
| `sensor.electricity_charge_balance_*` | 国网余额/应交金额 | CNY |
| `sensor.last_electricity_usage_*` | 国网最近日用量 | kWh |
| `sensor.month_electricity_usage_*` | 国网最近月用量 | kWh |
| `sensor.yearly_electricity_usage_*` | 国网年度用量 | kWh |
| `sensor.shrq_charge_balance`（多户号可能带后缀） | 上海燃气本期费用 | CNY |
| `sensor.last_shrq_usage`（多户号可能带后缀） | 上海燃气本期用量 | m³ |
| `sensor.yearly_shrq_usage`（多户号可能带后缀） | 上海燃气年度用量 | m³ |
| `sensor.last_pdwly_usage_total` / `_water` / `_dirty` | 浦东威立雅本期总/生活水/污水用量 | m³ |
| `sensor.last_pdwly_charge_total` / `_water` / `_dirty` | 浦东威立雅本期总/生活水/污水费用 | CNY |

实体值来自第三方接口，账单月份、费用是否包含附加项目应以相应官方账单为准。新容器
首次运行可能触发登录和验证码；不要因一次失败就连续重启或重复登录，以免触发网站
风控。当前代码未提供可供外部访问的 Web UI，也不会自动生成 Grafana 仪表盘。

## ARM64 和镜像验证边界

基础镜像、Playwright 的 Debian 12/Chromium 路径和本项目锁定的 ONNX Runtime 依赖均
有 ARM64 发布物，但本仓库提交不等于在你的 NAS/树莓派上已完成登录验证。首次部署请在
目标主机执行：

```bash
docker compose build --pull
docker compose run --rm sgcc_sh_ebilling_v2 \
  python -c "import sys, numpy, onnxruntime, PIL, cv2, ddddocr, playwright; print(sys.version); print(numpy.__version__, onnxruntime.__version__, PIL.__version__, cv2.__version__)"
```

检查通过后再执行 `up -d`。若使用 ARM64，仍需再做一次不带真实账号的 Chromium 启动
冒烟；浏览器二进制、内存、供应商 API 和目标网站的实际行为必须在目标架构单独确认。
本次准备没有宣称 ARM64 的真实登录已验证，也没有复制任何上游 GitHub Actions 或发布镜像。

## 故障排查

- `401` 或 `Connection refused`：检查 `HASS_URL` 是否从容器可达、端口是否正确，以及
  HA 长期令牌是否仍有效；容器内不要填写 `localhost`。
- LLM `401`、模型不支持图片或余额不足：检查 `LLM_BASE_URL`、模型名和供应商计费；
  DeepSeek 纯文本模型不能替代视觉模型。验证码图片会发送到该 API，按供应商政策处理。
- Chromium 启动失败：先用 `docker compose build --pull` 重建，确认磁盘/内存和
  `/dev/shm`；Compose 已提供 1 GiB shm。不要用关闭 TLS 校验的 pip 镜像规避下载问题。
- SQLite 无历史数据：即使 `DB_TYPE=mysql`，上海燃气/浦东威立雅仍依赖运行目录下的
  `data/homeassistant.db`；确认该文件和容器日志，不要把旧版数据库直接覆盖 v2 数据。
  国网 MySQL 的表则由 `MYSQL_*` 指向的数据库管理。`working_dir=/data` 与 `/data` 卷
  用于保证本地 SQLite 路径落在持久化目录。
- 上海燃气/威立雅失败而国网正常：分别检查对应账号、户号列表和上游接口；不要把空值
  当作本期账单。真实账号、Cookie、验证码截图和日志不要上传 GitHub。

## 贡献者与致谢

感谢以下开发者及其项目对本仓库的贡献和支持：

- [ARC-MX](https://github.com/ARC-MX)：国家电网项目 [sgcc_electricity_new](https://github.com/ARC-MX/sgcc_electricity_new) 的作者。
- [xudingjun3131](https://github.com/xudingjun3131)：在国家电网项目基础上增加上海燃气和浦东威立雅数据。
- [86dvin](https://github.com/86dvin)：通过[原项目 PR #2](https://github.com/xudingjun3131/sgcc_shgas_veolia/pull/2) 提供架构更新和数据源移植。
- [sunflyonbed](https://github.com/sunflyonbed)：上海供水 Home Assistant 集成 [ha-sh-water](https://github.com/sunflyonbed/ha-sh-water) 的作者；本仓库通过子模块和安装说明引用该独立项目。
- [feihongg](https://github.com/feihongg)：维护本 V2 复刻版并进行后续修复。

## 来源和许可

- 原始项目：[xudingjun3131/sgcc_shgas_veolia](https://github.com/xudingjun3131/sgcc_shgas_veolia)。
- 上游国家电网项目：[ARC-MX/sgcc_electricity_new](https://github.com/ARC-MX/sgcc_electricity_new)。
- 新架构参考：[原项目 PR #2](https://github.com/xudingjun3131/sgcc_shgas_veolia/pull/2)。
- 上海供水子模块：[sunflyonbed/ha-sh-water](https://github.com/sunflyonbed/ha-sh-water)。

原项目的 Apache-2.0 `LICENSE` 必须随仓库保留；上海供水子模块继续按其上游仓库的
许可和说明使用，不能把主项目许可证自动扩展到子模块代码。所有修改应保留原作者来源
和许可证声明。
