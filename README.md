# Daily Paper Digest

化学/材料方向的 AI 文献日报：自动抓顶刊 RSS → 大模型打分解读 → 生成报告并推送。自带网页控制台管理文献库。

> 📦 **完整安装与配置指南（macOS / Windows PowerShell / AI Agent 插件）见 [INSTALL.md](INSTALL.md)**

## 功能

- 多期刊 RSS 订阅（可在网页端添加/OPML 导入）
- LLM 相关性打分（0–10）、单段摘要译文与全文深度解读，支持任意 OpenAI 兼容 API
- 分层全文获取（Unpaywall → HTTP → 浏览器 → OpenAlex 摘要）
- 日报/周报生成，邮件与飞书推送
- 网页文献库：检索筛选、收藏笔记标签、AI 问答、阅读清单
- 研究专题、趋势、作者/引文追踪、Zotero 同步、期刊 IF 与分区展示

## 文献探索

启动网页后进入 [文献探索](http://127.0.0.1:8080/#explorer)。可输入关键词、单篇论文 DOI 或完整题名，也可以在本地解析 15 MiB 以内 PDF 的首页 DOI。综合调研会从主题候选中选择种子扩展引文。检索词将提交给所选数据库，默认使用 OpenAlex 和 Crossref，可选 Semantic Scholar。

选择「一句话找文献」后，可用中文输入“找近五年用分子模拟研究 MOF 分离乙烷和乙烯的论文，只要中科院一区、二区，排除综述”。提交时当前模型会收到需求和日期，生成英文检索式、同义词和筛选条件。系统合并数据库候选，按当时可用的英文题名、摘要及期刊分级筛选。展开「英文检索与筛选依据」可核对每组词和条件。结果不足时可调整条件新建。更新复用首次生成的检索计划，包含已换算的固定年份范围。

每次保存排名前 1 至 200 篇，实际检索式可在「检索记录」中查看。检索分综合标题、摘要词频和引文关系，用于本次排序。更新会保留旧版本，「本版新增」指此前保存的版本中未出现过的论文。按天、周或 30 天追踪需要网页服务保持运行，归档会暂停更新。可设置检索分门槛，将新增结果展示于今日精选。

川大分级可与中科院、JCR 条件叠加。运行 `python scripts/cache_scu_ranks.py` 可更新本机 `data/db/scu-ranks.json`。数据取自 [SCU / HX-2025 期刊分级助手](https://chromewebstore.google.com/detail/aikhhfekpgfmdcoloneojoijaaoomnen) 的 SCU 字段，不使用华西等级或综合最高等级。版本号对应扩展，川大目录年份未注明。未匹配不代表低等级，正式认定请通过[四川大学图书馆](https://lib.scu.edu.cn/)核对。

新检索会在后台按 DOI 补查缺失摘要，旧版本可在「文献列表」单篇或整版补查。补查会向 OpenAlex、Crossref、Semantic Scholar、Europe PMC 和 OpenAIRE 查询 DOI，必要时访问出版页面和开放 PDF。OpenAIRE 文献描述单独标注。结果按 DOI 在本地跨版本复用，不改变检索排名。点击「翻译摘要」会直接将题名与摘要或描述发给配置的模型，译文按原文内容缓存。

点击「模型 API」在全局设置中指定 OpenAI 兼容的 Base URL、API Key 和模型名。普通检索不调用模型。主动启用英文检索词生成、评分或提问时，问题或所选文献的题录与可用摘要会发给该服务。调研一次最多 20 篇，未选择时默认取前 10 篇。定时更新复用已经生成的检索词。

候选记录单独保存。点击「加入文献库」或确认导入 Zotero 时才保存所选论文。导入窗口中点击「使用默认分类」可展开分类树，搜索时显示完整路径。选中父分类后点「新建子分类」并填写名称，确认导入时才创建，同一父分类下的同名分类会复用。保留默认选项时可新建顶级分类。Zotero 每批最多 50 篇，需要 DOI 和有写入权限的账户设置。导入先保存至本地，再查重和写入 Zotero。远端失败时本地记录仍保留。删除探索不会删除已入库的文献或 Zotero 条目。

期刊标签采用 [journal-rank-data](https://github.com/yeahzelin/journal-rank-data) 的 2025 版公开整理表（GPL-3.0）。在项目根目录运行 `python scripts/cache_journal_ranks.py` 可重建 `data/db/cas2025.csv`，自定义数据库须将该文件放在数据库同目录。展示中科院大类分区、Top、JCR 最佳分区及 IF。指标按数据版本显示，不能当作论文发表当年的指标。未匹配时回退至本地期刊表并标记来源。

## 快速开始

```bash
pip install -r requirements.txt            # 工作台主体依赖
pip install -e ".[mcp]"                   # 如需 MCP/AI 客户端接入，安装 MCP SDK
cp config/config_template.yaml config/config.yaml
# 编辑 config.yaml：填入 API Key、research_topics 等

python src/main.py --collect-preview   # 只读采集预览（不调用模型/不入库）
python src/main.py --trial             # 小批量评分试运行（不生成日报/不推送）
python src/main.py                     # 立即跑一次
python src/main.py --schedule          # 每日定时（阻塞）
python src/main.py --weekly            # 生成周报
```

> 采集与评分的管控规则（日期准入、评分预算、来源游标、存量处置）见 `AGENTS.md` 的「采集与评分管控」一节。

从零开始（含 ZCode / Codex 插件接入、初始化、认证与常见故障）的完整步骤见
`plugin/README.md`（受版本控制，克隆后即可阅读）。插件可作为 ZCode 插件或
Codex 插件安装，两种客户端共用同一份 MCP 服务器与 Skill。

### wheel 安装与数据目录

```bash
python -m pip install .             # 或 pip install /path/to/daily_paper_digest-*.whl
# 推荐：直接使用绝对配置路径，程序自动把其所在数据目录作为根目录
mkdir -p "$HOME/dpd-data/config"
daily-paper-digest --init-config --config "$HOME/dpd-data/config/config.yaml"
# 编辑配置后，CLI 与 Web 都只需传同一个绝对配置路径
daily-paper-digest --config "$HOME/dpd-data/config/config.yaml"
daily-paper-web --config "$HOME/dpd-data/config/config.yaml" --host 127.0.0.1 --port 8080
# cron / Docker 等需要强制覆盖时，仍可设置 DPD_DATA_ROOT
```

数据根目录按以下优先级选择（启动进程时确定）：

1. 环境变量 `DPD_DATA_ROOT`，支持 `~`；显式设置时优先级最高。
2. 未设置环境变量且传入绝对 `--config` 时：`<root>/config/config.yaml` 自动推断 `<root>` 为数据根；其他绝对配置文件使用其所在目录。
3. 未设置环境变量且使用相对 `--config` 时，源码/editable 安装使用仓库根；wheel 安装按平台使用默认用户数据目录。

| 内容 | 相对于数据根的默认位置 |
|------|------------------------|
| 配置 | `config/config.yaml` |
| SQLite 数据库及流水线锁 | `data/db/chem_daily.db`、`data/db/.pipeline.lock` |
| 日志 | `data/logs/YYYY-MM-DD.log` |
| 日报 / 周报 | `data/output/` |
| 数据库备份 | `data/backups/`（可用 `backup.directory` 覆盖） |

CLI/Web 共用的配置加载器将 `database.path`、`output.output_dir`、`fetcher.upload_dir` 和 `backup.directory` 中的相对路径锚定到数据根，绝对路径保留。`--config` 的相对路径也基于数据根，不基于当前工作目录或配置所在目录。wheel 内只包含只读配置模板，不包含个人配置或数据库；`--init-config` 不执行抓取、模型调用或推送。

安装不会自动迁移已有数据。已有部署可将 `DPD_DATA_ROOT` 指向原仓库根目录继续使用；切换到其他目录前应自行备份并迁移 `config/` 和 `data/`。旧版备份可能位于 `data/db/backups/`，新的默认位置不会自动搬移或清理旧备份。

### 网页控制台

```bash
PYTHONPATH="src:.deps" python src/web_server.py --config config/config.yaml --host 127.0.0.1 --port 8080
```

默认只监听本机；若显式监听非本机地址，必须配置 `web.api_token` 或 `WEB_API_TOKEN`。设置 `web.readonly: true` 后，服务端会拒绝所有写操作。打开 http://127.0.0.1:8080/

主要页面：今日精选、文献库、阅读清单、研究专题、趋势、日报与周报、追踪、订阅、任务、设置。

本机默认可直接使用；API Token 可在「设置」中启用。调度设置支持严格的 `HH:MM` 和 IANA 时区（如 `Asia/Shanghai`）。详见 `AGENTS.md`。

**「设置」页可改的内容**：模型（提供方/Base URL/模型名/API Key）、相关性阈值与研究方向、抓取参数、推送渠道（邮件开关、SMTP 服务器/端口/发件账号/授权码、收件人，飞书开关与 Webhook）、Zotero、追踪间隔、OpenAlex API Key，以及服务端 Token。所有密钥只保存在本机 `config.yaml`，页面只回显掩码；留空表示保持不变，授权码与 Token 另有「清除」入口。SMTP 授权码是邮箱服务商生成的专用密码，不是邮箱登录密码。

**Token 与访问地址**：Token 只在需要时配置。只监听本机（`--host 127.0.0.1`）时无需 Token；显式监听非本机地址时**必须**配置 `web.api_token` 或 `WEB_API_TOKEN`，否则拒绝启动。浏览器把 Token 存在 localStorage，而 localStorage 按**源**隔离——`http://localhost:8080` 与 `http://127.0.0.1:8080` 属于不同源，所以请固定用一个地址打开控制台，否则需要重新连接。Token 不匹配时页面会明确提示去「设置 → 输入服务端 Token」重新连接。

### 选中文献推送 Zotero

在「设置 → Zotero」配置凭据和目标 Collection 后，可从文献库勾选批量推送，或在单篇详情页推送。
文献库的批量推送在后台执行，每个任务最多 1000 篇，超限会明确拒绝；原同步批量接口仍限制每批 100 篇。
条目创建后先保存本地 Zotero key，再处理笔记和开放获取 PDF。页面分别提示失败和待补齐内容；
批量操作保留未完成条目的勾选，再次推送会检查远端已有笔记和 PDF，仅补齐缺失部分。
单篇详情页的「检查 / 补齐 Zotero 附件」也可用于重试。没有 OA PDF 时会明确提示，不能保证每篇都有附件。
若提示远端条目已存在但本地记录保存失败，请保留提示中的 key；无 DOI 的条目应先恢复本地关联再重试，避免重复创建。

### 后台任务与失败重试

文献库的「推送 Zotero」和「译标题」提交后立即返回，可在文献库提示区或「任务 → 后台推送与翻译」
查看已处理数量、逐项结果和失败原因。刷新或关闭页面不影响服务端处理；成功完成的条目不会在重试中重复处理。
标题翻译按最多 20 篇一组处理，进度在每组结果保存后更新。后台任务共用一个执行槽位，已有任务运行时会明确提示稍后提交。

任务进度复用 SQLite 的 `task_runs`，不需要新建数据库或迁移历史文章。运行时使用配置快照，任务记录不保存凭据。
服务重启后遗留任务标记为中断，不会自动重新调用模型或写入 Zotero；点击「仅重试失败 / 未完成项」会建立关联的新任务。
Zotero 中断时可能已创建但未保存本地关联的无 DOI 条目，以及明确标记需人工核对的条目，须先恢复关联再重试。

新增接口：`POST /api/batch-tasks`（`kind`: `zotero` / `translate`，`ids`: 正整数数组，可选 UUID `request_id` 用于重复提交识别）
返回 HTTP 202 和任务编号；`GET /api/batch-tasks` 列出最近 20 项，`GET /api/batch-tasks/{task_id}` 查询指定任务，
`POST /api/batch-tasks/{task_id}/retry` 仅重试可恢复的失败或未完成项。接口沿用现有 Token、读取保护和只读模式约定。
旧的同步推送、翻译接口继续保留，供现有客户端使用。

### 开发环境

依赖清单已合并为单个 `requirements.txt`：上半段是运行时依赖（wheel 打包只声明这一段），下半段是开发/测试工具（pytest 等），生产部署可忽略下半段：

```bash
python -m pip install -r requirements.txt   # 运行时 + 开发/测试工具
python -m pytest -q
python -m unittest discover -s tests -v
```

MCP SDK 和需要运行中 Web 服务的验收脚本仍按 `.[mcp]` 与 `tests/mcp_*.py` 单独执行。

## 配置要点

| 项 | 说明 |
|----|------|
| `llm.provider` / `api_key` / `base_url` / `model` | DeepSeek / Qwen / 任意兼容接口 |
| `research_topics` | 用于相关性打分的研究方向关键词 |
| `relevance_threshold` | 入库阈值（0–10） |
| `fetcher.use_fulltext` / `use_browser` | 全文与浏览器渲染开关 |
| `zotero.api_key` / `collection` | 推送到 Zotero（collection 可用名称或 key） |
| `output.email` / `output.feishu` | 邮件 / 飞书推送 |
| `openalex.api_key` | 可选。OpenAlex 列表查询消耗额度（10 credits/次，免费 10,000/天），也可用环境变量 `OPENALEX_API_KEY` |
| `processing.max_score_articles_per_run` / `trial_max_score_articles` | 每轮评分预算（默认 100 / 试运行 30）；超额文章延期到下轮，不会丢 |
| `fetcher.collection_budget_seconds` | Step 1 采集总时长上限（默认 300 秒，超时跳过剩余来源并保留游标） |

环境变量可覆盖敏感项：`DEEPSEEK_API_KEY`、`QWEN_API_KEY`、`ZOTERO_API_KEY`、`EMAIL_PASSWORD`、`FEISHU_WEBHOOK_URL` 等。

评分按论文与**最匹配的一个研究方向**判断，方向的排列顺序不代表优先级。实质研究任一方向通常给 6–7 分，方法或体系高度相关给 8–9 分，10 分需有直接契合研究问题的明确依据；只提到关键词或使用常规辅助计算不自动算高度相关。新规则只影响之后的评分，不会因为提示词更新而批量重评旧文献。

原来只按标题评分的文章，在采集或补全时拿到摘要后，只要还在当前日期窗口内，就会随下一轮任务重新评分，占用原有单轮预算。重评失败保留原分数与笔记，并在任务页显示失败；已成功的解读不重复生成。手动添加仍默认 8 分并收藏，但明确标记为**手动评分**，不会混作模型结果自动重评。

仅有摘要时，AI 内容是一段连续、忠实的中文摘要译文；只有取得全文时才生成分节的深度解读。摘要翻译与全文解读在页面和日报中分别标注，截断或混入模型思考过程的译文不会作为成功结果保存。

Nature 官方 RSS 的发表日期有时放在 `dc:date` 中，程序会保留这一来源标记并读取日期；普通文章的更新时间不会冒充发表日期。没有完整日期的文章继续保留待核验。再次采到同一篇文章的可信发表日期时，可以恢复正常处理；升级本身不会把所有历史待核验文章改成当天。

## 注意

- `config/config.yaml` 与本地数据库已在 `.gitignore`，**不要提交到公开仓库**
- 运行日志：`data/logs/YYYY-MM-DD.log`
- 详细架构与流水线说明见 `AGENTS.md` / 源码注释
