# Daily Paper Digest — Agent 工作约定

## 项目目标与入口

本项目是面向化学/材料研究的个人文献工作台：RSS 与作者/引文追踪 → 去重 → 相关性评分 → 全文获取 → AI 解读 → 日报/周报与推送，同时提供阅读清单、专题、笔记、问答和 Zotero 集成。

开始工作时先阅读本文件、README.md 和相关代码，检查 `git status --short`。用户明确限定“审查/规划”时只分析或编写指定文档，不自动执行产品改造。

## 源码地图

- `src/main.py`：配置加载、环境变量、RunLock、分阶段流水线、调度、周报及备份入口；`--digest-dry-run` / `--digest` 为 Phase0 Top-N 选择。
- `src/digest/`：Phase0 每日 Top-N（规则分类、freshness、软配额选择器、dry-run 解释）。
- `src/core/db.py`：SQLite、迁移、文章处理状态、阅读数据、专题、digest_entries 和任务记录。
- `src/core/analyzer.py`：评分、分析、证据上下文、流式问答和模型用量。
- `src/core/fetcher.py`、`src/fetchers/`：RSS、HTML/PDF/OA/浏览器回退；共享契约以 `fetchers/models.py` 为准。
- `src/core/tracking.py`、`src/integrations/`：作者/引文发现、OpenAlex、Crossref、arXiv（分类 RSS 优先 + 查询 API 回退）、Zotero、WoS。
- `src/processing.py`：日期准入与评分队列策略（纯函数，无副作用）；`src/utils/backlog.py`：存量处置（只读预览 / 备份后迁移 / 可恢复）；`src/utils/presets.py`：来源预设的导入与导出（`--import-sources` / `--export-sources`）。
- `src/core/notifier.py`、`src/utils/`：报告、推送、引用导出、周报、相似度和期刊指标。
- `src/core/batch_tasks.py`：后台 Zotero / 标题翻译任务，复用 `task_runs` 保存逐项进度，运行时使用配置快照并提供显式失败重试；服务重启只标记中断，不自动重放外部操作。
- `src/core/explorer.py`、`src/core/explore_*.py`、`src/core/abstract_*.py`：文献探索。`explorer.py` 管理探索、版本与定时更新，`explore_search.py` 检索排序，`explore_intent.py` / `explore_ai.py` 生成英文检索计划与模型调用，`explore_abstracts.py` 调度摘要补查，`abstract_sources.py` 查询元数据、`abstract_web.py` 核验出版页面与开放 PDF；界面在 `src/static/js/explorer.js` 与 `src/static/css/explorer.css`，样式只用 `tokens.css` 的变量。
- `src/integrations/explore_zotero.py`：探索结果导入 Zotero 与桌面同步状态核验；`zotero_client.py` 供各入口复用。
- `src/web_server.py`：标准库 ThreadingHTTPServer、API、TaskRunner、设置热更新和静态资源。
- `src/mcp_server.py`：MCP 服务器（`daily-paper-mcp`），把 HTTP API 包装为 25 个语义化工具供 AI agent 调用；薄层转换，业务逻辑不得下沉到此处。
- `src/static/`：原生 HTML/CSS/JavaScript，无前端构建步骤；页面使用共享 API 封装。
- `plugin/`：AI 客户端插件（MCP + Skill）。同一份插件目录带两套清单：ZCode 读 `.zcode-plugin/plugin.json`（内联 MCP 服务器），Codex 读 `.codex-plugin/plugin.json` + `.mcp.json`；`skills/daily-papers/SKILL.md` 是唯一的工作流指引。仓库根的 `marketplace.json`（ZCode）与 `.agents/plugins/marketplace.json`（Codex）指向 `plugin/`，供整仓库安装；改清单时两套 meta 必须同步，`tests/test_plugin_manifests.py` 会校验。
- `tests/`：unittest 测试；`setup.py` 负责 CLI 和 webassets 打包。
- `build/` 是生成副本，不在其中修复业务逻辑，也不通过手动同步它来替代构建验证。

## 采集与评分管控

- 统一日期准入：所有来源合并后按 `scheduler.timezone` 和报告日判断（`date_filter_days: 3` = 今天及前两天）；`needs_date` / `invalid_date` / `outside_window` 只隔离不评分，绝不补造日期，也不写 `score_status=failed`。
- 评分预算在摘要补查、翻译与模型调用之前生效（`processing.max_score_articles_per_run` / `trial_max_score_articles`）；延期文章保持 `eligible` 并记录排队时间，不得写成失败或 0 分。
- 相关性按最匹配的研究方向判断，各方向独立且不按排列顺序分主次；不因未涉及其他方向扣分，也不因仅提及关键词给高分。评分提示词版本用 `SCORE_PROMPT_VERSION` / `score_prompt_version` 记录，解读提示词版本独立保留。
- 原先仅按标题评分的文章，补到原文摘要且仍在当前日期窗口时，进入同一评分队列并占用同一预算；已按摘要评分和手动评分的文章不自动重评。失败保留原分数、依据和成功解读，在 `score_error` 记录重评失败，失败重试仍受单轮四分之一配额限制。
- 重复发现时，只按 DOI 或 URL 精确匹配补充缺失的摘要；不能按相似标题拼接内容。手动添加明确记为 `score_model=manual`、`score_basis=manual`，统计模型评分时单独处理；历史来源不明的评分保持原状。
- RSS 日期优先取原始发表日期；Nature 官方 RSS1/RDF 的条目 `dc:date` 可以作为缺失时的回退，记作 `rss_dc_date`。Atom 的 `updated`、修改时间、频道构建时间不能当成发表时间；不让解析器把年月或非法日期补成完整日期。再次发现同一篇日期待核验文章时，仅凭有效且仍在窗口内的来源日期恢复处理，不扫描或重写全库历史。
- 来源成功游标仅在"请求成功且完整、未截断、文章与准入记录已持久化"后推进（`record_source_result`）；预览模式（`--collect-preview` / run_mode=preview）不调用模型、不写业务库、不推进游标。
- 存量处置只用 `utils.backlog`：真实库执行前必须备份并经用户确认，禁止程序升级或首次启动时自动迁移。
- OpenAlex 走共享限速与串行门控（429 封顶 60 秒，读 `Retry-After`），可选 `openalex.api_key`；arXiv 优先分类 RSS（`rss.arxiv.org`），查询 API 回退需 3 秒节流。
- 按 DOI 补全元数据的顺序是先 OpenAlex、缺字段或未收录时回退 Crossref（新发表文献常已进 Crossref 但还没进 OpenAlex），补充来源要如实回传；arXiv 链接或编号（含 `10.48550/arXiv.*`）走 arXiv `id_list` 接口，且不得把 arXiv 链接写进 `doi` 字段。

## 文献探索

- 从 `/#explorer` 经 `/api/explore` 调用项目内模块，须可脱离本机 Agent 运行。候选与 `articles` 分开存放，不进入日报评分队列，也不套用日报日期窗口；仅主动保存或确认导入时才写入 `articles`，删除探索只清理所属版本、候选及回答，保留个人文献库和 Zotero 条目。
- `explorations`、`explore_versions`、`explore_hits`、`explore_answers` 及摘要缓存表随模块初始化以 `CREATE TABLE IF NOT EXISTS` 创建，只新增空表，不改动既有表。操作按探索 ID、版本和论文键校验；成功后原子写入新版本，失败保留上次结果，部分来源失败展示警告。
- 普通检索不调用模型；仅显式启用检索词生成、翻译、评分或提问时发送必要材料，每次操作的调用次数有上限，复用全局设置的 OpenAI 兼容服务商、Base URL、API Key 和模型名，不硬编码供应商或另存密钥。定时更新不调用模型，归档或只读时暂停。检索分、AI 分与日报分分开，回答按当版原始排名核对引用并注明依据范围。
- 摘要补查由 `explore_abstracts.py` 调度，`abstract_sources.py` 查询元数据，`abstract_web.py` 核验出版页面及开放 PDF：仅 https、解析后校验 IP 为公网地址、逐跳校验重定向并限制大小与时长。摘要和译文独立缓存，不修改排名。
- 用户提供的种子 PDF 以 base64 随请求上传，仅在内存中解析首页 DOI，不落盘。
- Zotero 导入先保存本地，再按已有同步键和 DOI 查重；已有条目复用并补分类或标签，分别报告部分失败，重试避免重复创建。云端写入后可通过本机只读 Local API（仅回环地址、绕过代理、限时）核验同一用户库的分类与条目同步状态，延迟不误报云端失败。
- 网页停止服务 `POST /api/server/shutdown`：复用 readonly 与 Token 检查，只接受 JSON 请求体并要求 `confirm: true`；响应返回后延迟停止调度与探索循环并退出进程，进行中的后台任务随进程中断。

## 数据与配置约束

- 不提交实际 `config/config.yaml`、API Key、邮件密码、用户数据库、日志、全文、报告或本地依赖。示例配置仅使用占位值。
- 保留现有未提交修改；只暂存本任务明确涉及的文件，禁止为方便提交而使用 `git add .`、覆盖式 checkout 或强制推送。
- 迁移保留文章 ID、收藏、笔记、标签、聊天、专题关系和外部同步标识。使用 SQLite backup API 备份，迁移可重复执行，并在临时旧库样例上验证。
- 摘要与全文分别保存；证据等级由 FetchResult 判定并持久化，不能按文本长度猜测全文，也不能将 AI 解读当成原文。仅摘要路径保存一段完整中文译文，全文路径才生成分节深度解读；两者用 `analysis_evidence_level` 区分。
- 去重与处理状态分离。失败不能伪装成低相关或成功；重试保留成功阶段。日报同日更新和推送重试必须有明确幂等语义。
- 追踪游标仅在成功完成相应采集及持久化后推进；失败应可重试，同一文章可关联多个来源。
- CLI 与 Web 使用同一配置加载和环境变量优先级。设置先校验、再原子写入，再同步运行时对象；运行中的任务使用配置快照。
- Token 留空、不修改、替换、清除必须语义明确。读取保护开启时检查共享 GET 封装、报告访问和新浏览器认证入口。
- 用户已经明确授权的操作无需重复确认；普通测试使用模拟服务。真实付费模型、整库重分析、邮件/飞书发送、Zotero 写入只在任务明确包含这些操作时执行。

## 实现习惯

- 延续 Python + SQLite + 原生 JS；模块拆分随实际变更推进，不无故整体更换框架。
- 复用共享数据模型、数据库方法、配置和 API 封装，避免新增另一套状态或认证实现。
- 外部请求设置超时，区分认证、限流、暂时失败和解析错误；日志不暴露凭据。数据库连接、浏览器、流和锁在异常路径也要释放。
- 展示论文或模型文本时转义 HTML、限制链接协议。UI 显示加载、空数据、失败和部分成功状态；保存失败不得显示成功。
- 科研结论、期刊指标、推荐理由须保留来源与时间；原文事实、模型推断和个人笔记明确区分。

## 验证方法

使用项目可用的 Python 环境，不依赖特定机器的绝对路径。依赖清单统一为单个 `requirements.txt`（上半段运行时依赖，下半段开发/测试工具，`setup.py` 只读取运行时那段）；完整开发/测试环境需 Python 3.10+。没有安装依赖时先报告环境情况，不把缺依赖归为业务失败。

从仓库根目录运行：

```bash
PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python3 -m pytest -q
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python3 -m unittest discover -s tests -v
for f in src/static/js/*.js; do node --check "$f" || exit; done
git diff --check
```

本地已有 `.deps` 且兼容当前解释器时，可临时使用 `PYTHONPATH=src:.deps`；这不替代干净安装验证。为避免测试默认输出落到真实数据目录，可从临时目录启动测试，并将源码和 tests 参数改为绝对路径。

- 测试使用临时数据库/输出目录、假凭据及模拟 LLM、抓取、推送和第三方服务；HTTP 测试只绑定 localhost 临时端口。
- 行为修复添加覆盖实际触发条件的回归测试，不仅测试内部辅助函数。Mock 使用 patch/context manager 或 addCleanup 恢复。
- 前端行为改动除语法检查外，应验证完整用户路径；语法通过不等于浏览器交互正确。
- 涉及安装时构建并在干净环境验证 wheel、CLI 和静态资源；涉及版本声明时验证最低支持 Python。
- 文档变更检查命令、链接、路径和差异即可；如果进行全库审查，记录实际测试结果及未验证范围。

## 提交与交接

完成后说明修改内容、验证结果、已知问题和未执行的外部操作。用户要求 commit/push 时，检查暂存差异及敏感信息，提交明确范围，使用正常 push，并核对远端提交 SHA；若推送失败，保留本地提交并报告具体原因，不重置或强推。与本任务无关的工作区修改保持原状。
