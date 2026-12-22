# fn-musicdl · 飞牛音乐下载器

基于开源项目 [`musicdl`](https://github.com/CharlesPikachu/musicdl) 封装的飞牛 fnOS 原生音乐下载器：
**单行搜索 → 过滤 → 点击/右键下载 → 下载队列（1s 轮询状态）→ 下载历史**。

> **本项目仅供学习、研究和个人自用，请勿用于商业用途。本项目与 musicdl 原作者无关，也未获得其官方背书。**

仓库地址：<https://github.com/ccc-me/fn-musicdl>

## 免责声明

- 本项目基于开源项目 [`musicdl`](https://github.com/CharlesPikachu/musicdl)（作者 CharlesPikachu / Zhenchao Jin）实现，感谢原作者的开源工作；本项目仅做 Web 界面、下载队列和飞牛 fnOS 适配封装。
- **本项目仅供学习、技术研究和非商业交流使用**，不提供、不存储、不分发任何音乐资源；所有音乐版权归原权利人所有。
- 搜索结果和下载链接均来自第三方公开接口，本项目只做界面和下载流程封装。请遵守所在地区法律法规及平台协议，下载内容请于 24 小时内删除，不得用于商业传播或二次分发。
- `musicdl` 使用 PolyForm Noncommercial 1.0.0 许可（以该仓库 LICENSE 为准）；本项目同样使用 [PolyForm Noncommercial 1.0.0](LICENSE) 许可，仅限非商业用途，如需商业使用请自行联系原作者获取授权。
- 如认为本项目代码或内容侵犯了您的合法权益，请通过 [GitHub Issues](https://github.com/ccc-me/fn-musicdl/issues) 或邮箱 `zhangyu.me@outlook.com` 联系本人，核实后会立即删除相关内容或停止维护。
- 本项目仅供学习交流，未授予商业使用许可；转载或二次分发请注明出处并保留本声明。
- 因使用本项目产生的任何直接或间接后果，由使用者自行承担。

## 特性

- 低资源：`FastAPI + uvicorn` 单进程，前端为原生 HTML/JS 单页，无 PyQt、无前端框架、无容器开销。
- 手机端可用：响应式卡片布局、大号输入框/按钮，结果行直接「点击下载」（桌面仍可右键下载）。
- 下载目录可在设置里打开**目录浏览器**逐级选择，不再只能手输路径。
- 搜索结果**逐首增量显示**，musicdl 每解析出一首就立即上报，不用等整页、整个音源或全部音源返回；提示里会显示已完成音源数。
- 搜索工作目录改到应用缓存目录，避免下载目录未设置/不可写时 musicdl 静默返回空结果；搜索失败会显示具体音源错误。
- 下载文件按「歌手 - 歌名.扩展名」命名，重名时自动追加 `(1)`；不再使用歌曲 ID 作为文件名。
- 下载队列与历史持久化到 SQLite（`${TRIM_PKGVAR}/state.db`）。**下载队列只显示正在等待/下载的任务，任务结束（完成或失败）后自动归档到「下载历史」**，两处不再重复；重启后历史继续保留，未结束的任务标记为中断失败后也进入历史。完成项显示「已保存到：目标路径」，方便直接定位文件；历史可单独清空，不影响队列。
- 应用重启时，上次未完成的下载会标记为失败并提示重新搜索（musicdl 歌曲对象只在内存中，无法断点续传）。
- 下载先写同目录隐藏临时文件（`.musicdl-*`），提交前做完整性校验（Content-Length 大小、PyAV 全量解码、解码时长与容器时长比较）；对音源在最后一个完整 FLAC 帧后附带少量垃圾字节（酷我 FLAC 常见，按 CRC-16 精确定位帧尾，最多裁 512 字节，裁后必须全量解码且样本数与声明时长完全一致）的情况会自动裁掉后保存，并在任务信息里注明，不会把坏尾原样落位；校验通过后用 `os.replace` 原子替换为正式文件；**只有 `os.replace` 成功队列才显示「完成」**，失败或中断自动清理临时文件，不留下半截正式音频。完整性校验所需的 PyAV 已写入 `requirements.txt` 显式依赖，缺失时校验按失败处理，不退化为只查大小。
- musicdl 的 `search_results.pkl` / `download_results.pkl` 调试文件统一写入 `${TRIM_PKGTMP}/musicdl-pkl/`，不再写入下载目录；旧版本残留在下载目录的这两个文件会在服务启动、保存目录或加入下载任务时清理。
- socket 自愈：监督者每 2s 探活，uvicorn 进程退出、socket 文件被清理或失去响应时自动重建，长时间闲置不再需要手动重启。
- 低内存：只保留最近 5 次搜索；搜索结果剥离 `raw_data` 等大字段；下载完成后释放歌曲对象；所有用户共享单套运行时。设置页可查看服务 RSS 和缓存歌曲数。
- 经飞牛统一网关以 Unix Socket 接入（`/app/music-downloader`），复用系统登录态并携带 `X-Trim-*` 用户头。
- 应用自身数据仅落在飞牛 `TRIM_PKGETC / TRIM_PKGVAR / TRIM_PKGTMP`；下载目录由你指定。

## 目录结构

```text
app/                    后端（FastAPI + 搜索/下载管理 + SQLite 持久化 + socket 监督者）
web/                    简约单页界面（移动端优先）
packaging/fnos/         fpk 工程
├── manifest            fnOS 应用清单（INI，版本号由 pack.sh 注入）
├── config/privilege    运行权限
├── config/resource     应用资源
├── cmd/                生命周期脚本（main/install/upgrade/uninstall/config）
├── app/ui/config       桌面入口（统一网关）
├── app/ui/images/      入口图标
├── ICON.PNG            64x64 图标
├── ICON_256.PNG        256x256 图标
└── scripts/            应用内部启动/停止/状态脚本
tests/                  单元测试（假 musicdl，不访问网络与真实音乐库）
.github/workflows/      GitHub Actions（测试 + 打包脚本检查）
pack.sh                 .fpk 打包脚本（版本号注入、自动获取 fnpack/uv）
requirements.txt        运行依赖（含完整性校验用的 PyAV）
requirements-dev.txt    测试/开发依赖
LICENSE                 PolyForm Noncommercial 1.0.0
CHANGELOG.md            版本变更与修复说明
```

## 构建 `.fpk`

需要 `bash`、`curl`、`tar` 和 `sha256sum`（或 `shasum`）。`pack.sh` 会在缺失时自动下载对应平台的 `fnpack 1.2.3` 和 `uv 0.13.13`；其中 **uv 压缩包必须通过 sha256 校验**（Linux x86_64/arm64、macOS x86_64/arm64 均内置了对应哈希），校验失败会终止打包。**版本号作为构建参数传入，由构建过程注入到产物中，不需要手工改多处源码**：

```bash
./pack.sh 0.1.16          # 推荐：产物 dist/music-downloader-0.1.16.fpk
VERSION=0.1.16 ./pack.sh  # 等价写法
./pack.sh                 # 不传参数时取 app/version.py 中的 VERSION

FNPACK=/path/to/fnpack ./pack.sh 0.1.16
./pack.sh dist 0.1.16     # 只组装 fpk 工程目录（仍会注入版本号）
./pack.sh clean           # 清理 dist/ 与 .tools/
```

构建脚本会：

1. 组装 `dist/fpk/music-downloader/`；
2. 复制后端、前端、内部脚本，并放入随包的 `uv` 可执行文件（缺失时自动下载并校验 sha256）；
3. 把版本号写入暂存目录中的 `manifest`、`app/version.py`、`web/app.js`、`web/index.html`、`app/ui/config`，并校验各处一致、无占位符残留——**不会修改 Git 工作树里的源码**；
4. 调用 `fnpack build` 生成 `.fpk`（包含 `app.tgz`、`cmd`、`config`、`manifest`、图标等）。

源码里的 `app/version.py`、`packaging/fnos/manifest` 等保留基线值；**发版时以 `./pack.sh <版本号>` 的参数为准**。当前源码基线版本为 `app/version.py` 中的 `VERSION`。

## 安装

1. 打开飞牛 fnOS「应用中心 → 手动安装」，选择构建得到的 `dist/music-downloader-<版本号>.fpk`（例如 `0.1.16`）。
2. 首次安装会使用 NAS 的 `python3`（若存在 `/var/apps/python312` 则优先使用）创建 `TRIM_PKGVAR/venv`，并安装 `requirements.txt` 中的依赖（优先使用随包分发的 uv，缺失时回退 pip）。
   安装脚本会依次尝试阿里云、腾讯、清华和官方 PyPI，并设置 120 秒超时/重试，避免官方源大索引被截断；安装日志在 `${TRIM_PKGVAR}/logs/install.log`。
3. 安装完成后从应用卡片打开；入口路径是 `/app/music-downloader`。
4. 打开右上角「设置」→「下载目录」旁的「选择」按钮，逐级进入音乐目录（例如 `/vol1/1000/音乐`），点「选择此文件夹」后再点「保存设置」。
5. 首次搜索如果仍然没有结果，搜索框下方会显示具体音源错误；服务端日志 `${TRIM_PKGVAR}/logs/app.log` 中也会记录 `搜索音源 xxx 失败`。

> 本应用以 `run-as=root` 运行，原因是需要把音乐写入用户临时填写的任意目录（包用户无法默认访问用户的共享文件夹）。如果你希望改为包用户运行，需要自行给目标目录配置 fnOS 文件授权/ACL。

## 运行与日志

- socket：`${TRIM_APPDEST}/app.sock`
- 配置：`${TRIM_PKGETC}/config.json`
- 队列与历史数据库：`${TRIM_PKGVAR}/state.db`
- venv / pid / 日志：`${TRIM_PKGVAR}/`
- 主日志：`${TRIM_PKGVAR}/logs/app.log`
- 自愈日志关键字：`自动恢复服务`、`socket 文件不存在`

手动检查健康状态：

```bash
cd "${TRIM_APPDEST}"
"${TRIM_PKGVAR}/venv/bin/python" -m app.run --check   # 返回 0 表示健康
```

## 稳定性：socket 自动恢复

飞牛网关通过 `${TRIM_APPDEST}/app.sock` 访问应用。若 uvicorn 子进程退出、socket 文件被清理或连续探活失败，`app/run.py` 的监督者会自动结束旧子进程并重新拉起，无需手动重启应用。

生命周期脚本 `cmd/main` 只做参数分发，真正的启停逻辑在 `app/scripts/start.sh`、`stop.sh`、`status.sh`：

- `start` 会等到 socket 真正可连接才返回成功；
- `status` 通过 `/api/health` 探测真实可用性，未运行返回 3；
- `stop` 同时清理监督者、uvicorn 子进程和残留 socket。

## 内存占用

设置页底部会显示当前服务 RSS、缓存搜索次数/歌曲数、队列项数。主要控制手段：

- 只保留最近 5 次搜索，旧搜索的歌曲对象自动释放；
- 搜索完成后清除 `SongInfo.raw_data` 和预下载内容等大字段；
- 下载完成后释放队列项持有的歌曲对象；
- 所有用户共享一套运行时，不会因为多开页面/多用户重复创建 musicdl 客户端；
- 搜索工作目录和 musicdl 调试 pkl 都放在缓存目录。

基础占用主要来自 Python + `musicdl` 及其依赖（requests/lxml/cryptography 等），空载一般几十 MB；搜索历史越多内存越高，升级后会被限制在上限内。

## 手机端

- 结果行有整行宽的「下载」按钮，不依赖右键/长按。
- 设置面板包含下载目录、并发数、音乐源，手机上从右上角「设置」进入。
- 输入框字体不小于 16px、按钮高度 ≥ 44px，避免 iOS 聚焦缩放和误触。
- 增加 `<base>` 前缀兼容：网关入口无尾斜杠时，CSS/JS/API 仍然解析到 `/app/music-downloader/` 下。

## 本地开发（TCP）

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m app.run          # 无 TRIM_APPDEST → 0.0.0.0:8000
# 打开 http://127.0.0.1:8000
```

本地开发时应用数据默认落在 `~/.music-downloader/`。

## 测试与 CI

```bash
python3 -m venv venv
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pytest -q
```

测试不访问网络、不触碰真实音乐库与 fnOS 应用数据目录（通过 `tests/conftest.py` 指向临时目录）。覆盖下载完整性（截半/截尾/坏字节/标签变大/尾部垃圾自动裁剪/真截断不可误修/`os.replace` 失败/重名）、目标路径返回、SQLite 持久化与重启恢复、自动归档与历史清空。详见 [tests/README.md](tests/README.md)。

GitHub Actions（`.github/workflows/ci.yml`）会在 Python 3.11 / 3.12 上运行测试，并额外校验 `pack.sh` 的版本注入与非法版本号拒绝。

## 升级与卸载

- 升级：在应用中心上传新版本 `.fpk` 覆盖安装即可；`state.db`（队列与历史）和下载目录中的文件会保留，安装脚本会复用已有 venv 并只补差量依赖。
- 卸载：应用自身数据位于 `TRIM_PKGETC / TRIM_PKGVAR / TRIM_PKGTMP`，随卸载回收；**不会删除你下载目录里的音乐文件**。
- 重启/升级时，上次尚未完成的下载会标记为「失败」（提示重新搜索）并归档到下载历史；已完成/失败记录与其目标路径保留在下载历史中。

## 更新日志

完整版本变更与修复说明见 [CHANGELOG.md](CHANGELOG.md)。当前版本 **0.1.16** 的主要修复：

- 修复酷我 FLAC 末尾附带无效字节（尾部固定含 `0e55fff0`，常见 15/30 字节）导致整首下载失败：按 FLAC 帧尾 CRC-16 精确定位并自动裁尾，裁后全量解码且样本数与声明时长一致才落位，真截断仍判失败；
- 修复下载队列与下载历史重复：任务结束后自动归档到下载历史，队列只保留等待/下载中的任务；移除「清除已完成」按钮和 `/api/queue/clear`；
- 补齐 SQLite 持久化、目标路径展示、版本参数化构建、LICENSE、测试与 GitHub Actions。

## 环境要求

- 飞牛 fnOS（已在 1.2.x 验证），应用中心可安装 `python312`（本应用安装时会优先使用 `/var/apps/python312/target/bin/python3`）。
- 构建机：Linux 或 macOS，`bash`、`curl`、`tar`、`sha256sum`/`shasum`。
- 运行期首次安装依赖需要 NAS 能访问 PyPI（安装脚本内置阿里云/腾讯/清华/官方源回退）。
- 下载完整性校验依赖 PyAV，随 `requirements.txt` 安装；缺失时任务会明确失败，而不是静默保存不完整文件。

## 界面截图

> 截图待补充（搜索页、下载队列、下载历史中的完成项与目标路径）。欢迎通过 Issue 或 PR 补充到 `docs/` 并在本节引用。

## 许可证

本项目采用 [PolyForm Noncommercial 1.0.0](LICENSE) 许可，仅限非商业用途。`musicdl` 同样采用该许可，详见其仓库 LICENSE；如需商业使用请自行联系相关权利人获取授权。

## 说明

- `musicdl` 为第三方 pip 包，安装脚本会联网安装；各音乐源接口可能随平台变化，需实测可用性。
- 若安装时依赖下载失败，先确认 NAS 能访问 PyPI，再重新安装；错误详情见 `${TRIM_PKGVAR}/logs/install.log`。
- 随包分发的 `uv` 可执行文件约 38 MB，未纳入 Git 仓库；`pack.sh` 在缺失时会自动下载并校验 sha256（也可把已有二进制放到 `packaging/fnos/scripts/uv` 或通过 `UV_BIN=/path/to/uv` 指定）。`install.sh` 在 uv 不可用时会自动回退到 pip 安装依赖。

## 致谢

- [`musicdl`](https://github.com/CharlesPikachu/musicdl)：核心搜索与下载能力来自该项目。
- [FastAPI](https://fastapi.tiangolo.com/)、[uvicorn](https://www.uvicorn.org/)、[PyAV](https://pyav.org/)：Web 服务与音频完整性校验依赖。
- 飞牛 fnOS 应用打包与统一网关接入方式参考官方开发者文档。
