# Daily Paper Digest 项目工作约定

- 开始前检查 `git status --short`，阅读 `README.md` 和任务相关源码。只读审查、规划或文档任务不顺带改业务代码。
- 保留已有改动。仅在用户要求提交或推送时逐项暂存、检查敏感信息并核对远端 SHA。禁止全量暂存、覆盖工作区或强推。

## 按任务定位

| 任务 | 入口与依据 |
|---|---|
| 安装、启动、打包 | `INSTALL.md`、`requirements.txt`、`setup.py`。只编辑源文件，勿手改生成的 build 目录 |
| 采集、准入、日报 | `src/main.py`、`src/processing.py`、`src/digest/`、`src/core/notifier.py` |
| 抓取、追踪、证据 | `src/core/fetcher.py`、`src/fetchers/models.py`、`src/core/tracking.py`、`src/core/analyzer.py` |
| 网页与设置 | `src/web_server.py`、`src/static/index.html`、`src/static/js/app.js`、`src/static/js/api.js`、`src/static/js/settings.js`。原生 JS，无构建步骤 |
| 文献探索 | `src/core/explorer.py` 管理任务和版本，`src/core/explore_search.py` 检索排序，`src/core/explore_ai.py` 处理模型调用，`src/static/js/explorer.js` 与 `src/static/css/explorer.css` 负责界面 |
| Zotero | `src/integrations/explore_zotero.py` 处理探索导入，`src/integrations/zotero_client.py` 供各入口复用 |
| MCP 与插件 | `src/mcp_server.py` 只做 HTTP 适配。按 `plugin/README.md` 同步两端清单与市场入口，工作流维护在 `plugin/skills/daily-papers/SKILL.md` |

## 文献探索

- 从 `/#explorer` 经 `/api/explore` 调用项目内模块。关键词、相似论文、综合调研均须可脱离本机 Agent 运行。用户上传的种子 PDF 仅在本地解析首页 DOI。摘要补查由 explore_abstracts.py 调度，abstract_sources.py 查询元数据，abstract_web.py 核验出版页面及开放 PDF。摘要和译文独立缓存，不修改排名。
- `explorations` 保存主题与条件，`explore_versions` 保存检索式与统计，`explore_hits` 保存分版候选和评分，`explore_answers` 保存问题、选文与回答。操作按探索 ID、版本和论文键校验。
- 区分去重候选总数、本版保留数、历次保留结果中首次出现数。成功后原子写入新版本，失败保留上次结果，部分来源失败展示警告。
- 候选与 `articles` 分开。仅主动保存或确认导入时入库。删除探索只清理所属版本、候选及回答，保留个人文献库和 Zotero 条目。
- 探索调度由网页服务独立运行，默认不追踪。归档或只读时暂停自动更新。复用已生成的检索词，按用户阈值在 `src/static/js/today.js` 单独展示追踪新增，不自动加入日报评分队列。
- 保留用户自选 OpenAI 兼容服务商、Base URL、API Key 和模型名的能力。复用全局设置与任务配置快照，禁止硬编码供应商或另存密钥。
- 普通检索不调用模型。一句话找文献由 explore_intent.py 生成并保存英文检索计划，更新复用，按题名、摘要和分级在本地筛选。仅显式启用检索词生成、翻译、评分或提问时发送必要材料。区分检索分、AI 分与日报分，回答按当版原始排名核对引用，注明仅标题或摘要依据。
- Zotero 导入先保存本地，再按已有同步键和 DOI 查重。已有条目复用并补分类或标签，新增条目按选项附笔记或开放 PDF。分别报告部分失败，重试避免重复创建。

## 日报采集与评分

- 合并来源后按 `scheduler.timezone` 和报告日判断准入。缺失、无效、超窗日期仅隔离，不补造日期或记为评分失败。历史文献探索不套用日报窗口。
- 在摘要补查、翻译和模型调用前执行 `processing.max_score_articles_per_run` 与 `trial_max_score_articles` 预算。延期项保留 eligible 和排队时间，失败不得记为零分。
- 仅在来源请求完整、未截断且文章与准入记录均已持久化后推进游标。保留多来源关联和成功阶段，保证同日发布与失败渠道重试幂等。
- `--collect-preview` 不调用模型、不写业务库、不推进游标。真实库存量处置用 `src/utils/backlog.py`，先预览、备份并确认授权，禁止启动时自动处置。
- OpenAlex 复用共享串行门控，429 尊重 Retry-After 并封顶 60 秒。常规 DOI 补全先查 OpenAlex，再用 Crossref 补缺并记录来源。
- arXiv 优先分类 RSS，查询 API 回退间隔至少 3 秒。编号、链接及 arXiv DOI 走 id_list，禁止将链接写入 DOI 字段。

## 数据与外部操作

- 数据库以运行时 `database.path` 为准，默认 `data/db/chem_daily.db`。迁移沿用 `src/core/db.py` 的 SQLite backup API，在临时旧库验证重复执行和关联完整性，包括收藏、笔记、专题、聊天、探索版本及同步键。
- CLI 与 Web 保持一致的配置和环境变量优先级。设置先校验、原子写入再热更新。区分凭据留空、替换与清除，示例只用 `config/config_template.yaml` 占位值。
- 不提交真实配置、密钥、数据库、备份、日志、全文、报告或本地依赖。请求、错误和检索记录不得泄露凭据。外部请求设超时，异常路径释放数据库连接、流、浏览器与锁。
- 接口复用 Token、protect_read 和 readonly 检查。网页转义外部文本、限制链接协议，区分加载、空结果、失败和部分成功。改认证时验证新浏览器连接及报告访问。
- 分开保存摘要与全文，依据 FetchResult 标示证据等级。科研结论、期刊指标和推荐理由保留来源与时间，区分原文、模型推断和个人笔记。
- 真实付费调用、整库重分析、邮件或飞书发送、Zotero 写入仅在任务明确授权范围内执行。测试用临时库和输出目录、假凭据、模拟服务与本机临时端口。

## 验证与交接
- 从仓库根目录使用项目环境。开发与 MCP 用 Python 3.10+。`setup.py` 声明核心包支持 3.9，但探索评分使用 `zip(strict=True)`，发布前需核验最低版本。
- PowerShell 运行测试前设置 `$env:PYTHONPATH='src;tests'`、`$env:PYTHONUTF8='1'` 和 `$env:NO_PROXY='127.0.0.1,localhost'`。依赖以 `requirements.txt` 的运行与开发分段为准。

| 改动范围 | 最小检查 |
|---|---|
| 探索检索、模型、版本、Zotero | `python -B -m unittest discover -s tests -p 'test_explor*.py'` |
| 插件清单 | `python -B -m unittest discover -s tests -p 'test_plugin_manifests.py'` |
| 前端 | `node --check src/static/js/explorer.js`，对每个改动脚本执行相同检查，并在浏览器验证实际操作路径 |
| 跨模块或发布 | `python -B -m pytest -q`。打包变更另在干净环境验证 wheel、CLI 与静态资源 |
| 仅文档 | 核对路径、命令、链接和 `git diff --check` |

- 修复行为时补可复现的回归测试。交接说明改动、验证结果、已知问题与未执行的外部操作，区分缺依赖、平台限制和业务失败。
