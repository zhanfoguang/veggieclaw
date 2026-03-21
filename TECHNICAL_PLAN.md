# VeggieClaw 技术方案

## 1. 目标与范围

VeggieClaw 的目标不是单点“抓公众号文章”，而是形成一个围绕“素食理念传播”的内容智能体系统，完成以下闭环：

1. 采集多平台素食内容与事实素材
2. 将素材结构化入库，形成可检索知识库
3. 基于知识库和平台风格生成内容
4. 将内容分发到不同平台
5. 回收反馈数据，持续优化选题与创作策略

结合当前进度，技术上建议采用“两阶段架构”：

- Phase A：先做本地优先、单机可跑通的 MVP
- Phase B：当采集源、内容量、自动化任务增加后，再拆分成服务化架构

当前技术方案以 Phase A 为主，兼容未来扩展。

## 2. 总体技术路线

### 2.1 架构原则

- 本地优先：优先在单机环境跑通，减少部署复杂度
- 模块解耦：采集、知识库、创作、发布、反馈分层设计
- 数据留痕：所有采集、生成、发布过程可追踪、可复盘
- 可人工接管：关键环节支持人工确认，不强求全自动
- 面向 agent：所有能力尽量封装成 skill、CLI 或内部 API

### 2.2 推荐架构

```text
OpenClaw / CLI / Web Admin
            |
            v
      Orchestrator 层
  (任务编排 / 调度 / 状态机)
            |
  -----------------------------------
  |         |          |            |
  v         v          v            v
采集层     知识库层    创作层       发布层
  |         |          |            |
  -----------------------------------
            |
            v
        反馈分析层
```

### 2.3 当前建议的核心技术栈

| 模块 | 推荐技术 | 说明 |
|------|----------|------|
| Agent 编排 | OpenClaw + Python CLI | 当前已有基础，适合快速迭代 |
| 任务调度 | APScheduler 或 cron + Python worker | 先简单可靠，后续可升级 |
| 主业务语言 | Python 3.11+ | 便于采集、清洗、RAG、自动化整合 |
| 微信采集 | 现有 `wechat-article-exporter` + skill | 当前已跑到可用边缘 |
| 网页采集 | `clean-web-fetch` / `web-content-fetcher` skill + Python | 适合 RSS、新闻、博客 |
| 小红书 / 发布自动化 | Playwright | 相比 Puppeteer 更适合 Python 主栈 |
| 结构化存储 | SQLite | MVP 最合适，支持单机落地 |
| 全文检索 | SQLite FTS5 | 无需额外服务，足够支持早期检索 |
| 向量检索 | SQLite + 本地 embedding 缓存，后续可升级 pgvector/Qdrant | 先控制复杂度 |
| 文件存储 | 本地目录 + 元数据索引 | 存原文、图片、脚本、音频等 |
| LLM 调用 | OpenAI/Claude 兼容接口 | 统一封装 Provider 层 |
| TTS | 后续接 OpenAI TTS / 火山 / Minimax | Phase 4 再接入 |
| 管理界面 | 可选：轻量 Web Admin（FastAPI + HTMX/React） | Phase A 可先不做复杂前端 |

## 3. 系统分层设计

## 3.1 采集层

职责：

- 从目标平台采集原始内容
- 统一输出标准化素材对象
- 保存原始响应、清洗文本和结构化字段

建议拆分为以下 Connector：

1. `wechat_connector`
   - 基于现有 `wechat-article-exporter`
   - 输入：公众号名称或 `fakeid`
   - 输出：文章标题、链接、发布时间、作者、正文抓取任务

2. `xiaohongshu_connector`
   - Phase 1 先不做账号体系，优先做关键词搜索结果采集
   - 获取：标题、正文、标签、图片链接、点赞收藏评论等可见指标
   - 风险：风控高，需浏览器态或登录态

3. `web_connector`
   - 采集 RSS、新闻站、科研文章、博客、食谱网站
   - 使用已有网页内容抽取 skill 做正文清洗

4. `media_connector`
   - 采集 YouTube/B 站的标题、简介、字幕文本
   - MVP 可先只处理有公开字幕的视频

采集统一输出结构：

```json
{
  "source_type": "wechat",
  "source_id": "gh_xxx/article_xxx",
  "url": "https://...",
  "title": "标题",
  "author": "作者",
  "published_at": "2026-03-20T12:00:00Z",
  "raw_content": "...",
  "clean_content": "...",
  "metadata": {},
  "assets": []
}
```

## 3.2 知识库层

职责：

- 存储原始素材和清洗后的知识片段
- 支持按主题、来源、风格、标签检索
- 为创作模块提供 RAG 检索

建议采用“双层存储”：

1. 原始素材层
   - 保存采集结果原文、图片、链接、原始 JSON
   - 解决可追溯和再处理问题

2. 知识片段层
   - 将长内容切分为 chunk
   - 做摘要、标签、事实声明提取
   - 生成 embedding，供语义检索

知识库最小能力：

- 标签检索
- 全文检索
- 相似内容召回
- 事实型素材优先召回

### 微信公众号抓取专项实施步骤

这一节专门说明“如何把微信公众号历史文章抓取能力真正做出来”，避免方案只停留在抽象层。

#### 目标

目标不是抓取“自己公众号发过的文章”，而是：

- 输入一个目标公众号名称
- 搜索并定位目标公众号
- 拉取该公众号全部历史文章索引
- 后续按需补抓正文
- 将结果正式入库，供知识库和创作模块使用

#### 为什么不直接用官方 API

这里要先明确边界：

- 微信官方 API 更适合管理“自己账号”的素材、草稿和已发布内容
- 不适合直接跨账号抓“任意公众号全部历史文章”

因此这里采用的不是公众号开放平台的标准素材接口，而是公众号后台内部的搜索与文章列表链路。

#### 采用的实现路线

采用以下链路：

```text
本地 VeggieClaw CLI
-> wechat-article-exporter 本地服务
-> 微信公众号后台登录态
-> 搜索公众号
-> 拉取文章列表
-> VeggieClaw 入库
```

其中真正承担与微信后台交互的是：

- `wechat-article-exporter`

VeggieClaw 侧负责：

- 启动本地服务
- 管理登录态
- 调用搜索和文章列表接口
- 做分页同步、入库、去重、正文补抓

#### 分步骤实现

#### 步骤 1：启动本地抓取服务

实现内容：

- 本地启动 `wechat-article-exporter`
- 对服务做探活检查
- 统一记录运行日志

当前已知实现细节：

- 本机上 Node 访问微信时可能需要显式带系统证书
- 推荐环境变量：
  - `NODE_EXTRA_CA_CERTS=/etc/ssl/cert.pem`
  - `NODE_USE_SYSTEM_CA=1`
- 启动后不要只信传入端口，需实际探活确认服务监听端口

产出：

- 可访问的本地服务地址
- 服务运行日志

#### 步骤 2：建立公众号后台登录态

实现内容：

- 创建登录会话
- 获取登录二维码
- 用户使用“订阅号/服务号”扫码
- 轮询登录状态
- 登录成功后换取内部 `auth-key`

这里的 `auth-key` 是后续调用 API 的统一凭证。

注意：

- 必须使用订阅号或服务号登录
- 小程序登录不适用于这条链路
- 登录态会过期，需要支持重新扫码

产出：

- 一个可复用的 `auth-key`
- 一条有效的后台登录会话

#### 步骤 3：搜索目标公众号

实现内容：

- 输入公众号关键词
- 调用公众号搜索接口
- 返回候选公众号列表
- 选定目标后获取其 `fakeid`

`fakeid` 是后续抓历史文章的核心主键。

限制：

- 若目标公众号关闭搜索功能，则无法通过此路线抓取

产出：

- 公众号基础信息
- `fakeid`

#### 步骤 4：分页拉取历史文章列表

实现内容：

- 根据 `fakeid` 调用文章列表接口
- 通过 `begin` 和 `size` 分页遍历
- 一直抓到结果为空为止

最小输出字段：

- 标题
- 链接
- 发布时间
- 作者
- 封面等附加元数据

建议实现：

- 支持断点续跑
- 每次同步记录页数、文章数和错误信息
- 对链接或文章 ID 做去重

产出：

- 公众号文章索引列表

#### 步骤 5：将文章索引正式入库

实现内容：

- 将文章索引写入 `materials` 或独立的微信文章表
- 记录来源公众号、同步批次、抓取时间
- 建立唯一键避免重复入库

建议唯一性策略：

- 优先用文章链接或外部文章 ID
- 若存在异常，再用 `公众号 + 标题 + 发布时间` 辅助兜底

产出：

- 可重复检索和复用的文章索引数据库

#### 步骤 6：补抓正文内容

实现内容：

- 对文章链接再发起正文抓取
- 清洗 HTML
- 提取正文、摘要、图片链接
- 转换为 Markdown 或纯文本

这一步建议和“文章索引同步”解耦：

- 先抓索引
- 后补正文

这样即使正文抓取不稳定，也不会影响主列表同步。

产出：

- 可用于知识库入库的正文内容

#### 步骤 7：知识库加工

实现内容：

- 对正文做摘要
- 打主题标签
- 切分 chunk
- 写入全文检索和向量检索层

这一步完成后，微信公众号采集结果才能真正服务于：

- 选题
- RAG
- 风格学习
- 内容创作

#### 推荐的模块拆分

建议在代码层拆成以下模块：

1. `wechat_service_manager`
   - 启动和检查本地服务
   - 处理端口、日志、证书环境变量

2. `wechat_session_manager`
   - 管理二维码登录
   - 管理 `auth-key`
   - 检查是否过期

3. `wechat_account_search`
   - 搜索公众号
   - 获取 `fakeid`

4. `wechat_article_sync`
   - 分页拉历史文章列表
   - 支持断点同步和去重

5. `wechat_article_content_fetch`
   - 补抓正文
   - 清洗正文并转结构化内容

6. `wechat_ingest_pipeline`
   - 将索引和正文写入知识库

#### CLI 设计建议

建议优先做成明确的命令行链路，便于人工调试和 agent 调用。

示例：

```bash
veggieclaw wechat service start
veggieclaw wechat login
veggieclaw wechat auth status
veggieclaw wechat search --keyword "素食星球"
veggieclaw wechat sync-index --fakeid xxx
veggieclaw wechat fetch-content --material-id xxx
```

再往下可补一个高层封装命令：

```bash
veggieclaw collect wechat --account "素食星球"
```

这个高层命令内部再串联：

- 检查服务
- 检查登录态
- 搜索公众号
- 同步文章索引
- 选择是否继续补正文

#### 首期验收标准

第一阶段不追求评论、阅读量、留言等增强能力，只验收最核心链路：

1. 能稳定启动本地服务
2. 能完成一次有效扫码登录
3. 能搜索到目标公众号并拿到 `fakeid`
4. 能把该公众号的历史文章索引完整拉下来
5. 能把结果写进 SQLite

达到这 5 条，就说明微信公众号抓取能力已经从“实验”进入“产品可用”。

#### 已知风险与应对

风险 1：登录态失效

- 表现：`auth-key` 过期，接口报未登录
- 应对：每次同步前先检查登录态，失败则回到扫码步骤

风险 2：目标公众号关闭搜索

- 表现：搜不到公众号
- 应对：明确标记为平台限制，不作为系统故障处理

风险 3：正文抓取不稳定

- 表现：文章页格式变化、抓正文失败
- 应对：将“索引同步”和“正文补抓”解耦

风险 4：微信侧机制变化

- 表现：后台接口字段变化，现有工具失效
- 应对：尽量复用成熟开源项目，不自己重写底层协议

#### 当前最合理的落地顺序

推荐按以下顺序推进：

1. 固定服务启动方式和环境变量
2. 跑通二维码登录并拿到 `auth-key`
3. 做公众号搜索命令
4. 做文章索引分页同步命令
5. 做 SQLite 入库
6. 再补正文抓取和知识库处理

这样可以先把“最难的不确定性”解决，再做工程化扩展。

## 3.3 创作层

职责：

- 根据目标平台、主题、素材和风格生成内容
- 控制质量、风格一致性和事实引用

建议拆成 5 个步骤：

1. `topic_brief_generator`
   - 输入主题、平台、受众
   - 输出创作 brief，包括目标、情绪、结构、禁区

2. `retrieval_planner`
   - 从知识库召回事实材料、案例、参考风格

3. `draft_generator`
   - 生成初稿
   - 按平台使用不同 prompt 模板

4. `editor_rewriter`
   - 优化标题、开头 hook、段落节奏、结尾 CTA

5. `fact_and_policy_checker`
   - 检查事实引用、争议表述、过度医疗承诺、平台风险词

创作输出类型：

- 微信公众号长文
- 小红书笔记
- 播客脚本
- 视频分镜脚本

建议把每类内容定义为模板化 Pipeline，而不是只靠单次 prompt。

## 3.4 发布层

职责：

- 将创作结果发布为草稿或正式内容
- 管理账号、发布状态和失败重试

建议策略：

1. 微信公众号
   - 初期只做“生成可复制草稿”
   - 后续视可行性接草稿箱或浏览器自动化

2. 小红书
   - 明确走 Playwright 自动化
   - 初期目标：可打开浏览器、填写标题正文、上传图片、停在发布确认前

3. 播客
   - Phase 4 接 TTS 后先产出音频文件
   - 上传平台能力延后

4. 视频
   - MVP 先只输出脚本和镜头说明
   - 真正的视频生成与上传后置

## 3.5 反馈层

职责：

- 回收各平台表现数据
- 关联到素材和生成链路
- 驱动选题和 prompt 优化

最小数据字段：

- 发布时间
- 平台
- 内容类型
- 阅读/点赞/收藏/评论/转发
- 封面样式
- 标题风格
- 使用的素材集合
- 使用的 prompt 版本

这层的关键价值不是“看数据”，而是能回答：

- 什么题材表现最好
- 什么风格最适合哪个平台
- 哪些知识点更容易引发互动

## 4. 关键业务流程

## 4.1 素材采集流程

```text
创建采集任务
-> 调用 connector
-> 保存 raw content
-> 清洗正文
-> 打标签/摘要/分块
-> 写入知识库
-> 记录任务结果
```

## 4.2 创作流程

```text
输入主题/平台
-> 生成 brief
-> 检索相关素材
-> 生成初稿
-> 标题与结构优化
-> 事实/风险检查
-> 输出最终稿
-> 保存版本
```

## 4.3 发布流程

```text
选择内容版本
-> 平台格式转换
-> 生成封面/配图描述
-> 发布草稿或自动发布
-> 记录发布结果
-> 进入数据回收
```

## 5. 数据模型设计

MVP 建议使用 SQLite，核心表如下。

### 5.1 `sources`

记录采集源配置。

字段建议：

- `id`
- `type`：wechat / xiaohongshu / web / video
- `name`
- `account_identifier`
- `status`
- `auth_config`
- `created_at`
- `updated_at`

### 5.2 `materials`

记录采集到的原始素材。

字段建议：

- `id`
- `source_id`
- `external_id`
- `platform`
- `title`
- `author`
- `url`
- `published_at`
- `raw_text`
- `clean_text`
- `summary`
- `content_hash`
- `metadata_json`
- `created_at`

### 5.3 `material_chunks`

记录用于检索的切片。

字段建议：

- `id`
- `material_id`
- `chunk_index`
- `content`
- `token_count`
- `embedding_model`
- `embedding_vector_ref`

### 5.4 `tags` / `material_tags`

管理主题与风格标签。

标签示例：

- nutrition
- recipe
- environment
- ethics
- story
- science
- xiaohongshu_style

### 5.5 `content_projects`

表示一次创作任务。

字段建议：

- `id`
- `topic`
- `platform`
- `target_audience`
- `goal`
- `status`
- `brief_json`
- `created_at`

### 5.6 `content_versions`

保存每一版生成结果。

字段建议：

- `id`
- `project_id`
- `version_no`
- `title`
- `body`
- `outline_json`
- `prompt_version`
- `model_name`
- `source_refs_json`
- `quality_score`
- `status`
- `created_at`

### 5.7 `publish_jobs`

字段建议：

- `id`
- `content_version_id`
- `platform`
- `account_id`
- `publish_mode`
- `scheduled_at`
- `published_at`
- `status`
- `result_json`

### 5.8 `performance_metrics`

字段建议：

- `id`
- `publish_job_id`
- `captured_at`
- `views`
- `likes`
- `comments`
- `shares`
- `favorites`
- `raw_json`

### 5.9 `task_runs`

统一任务执行日志。

字段建议：

- `id`
- `task_type`
- `task_key`
- `input_json`
- `output_json`
- `status`
- `error_message`
- `started_at`
- `finished_at`

## 6. 模块与代码组织建议

建议仓库按以下结构扩展：

```text
veggieclaw/
├── README.md
├── PRODUCT.md
├── TECHNICAL_PLAN.md
├── apps/
│   ├── worker/                 # 定时任务、编排执行入口
│   ├── api/                    # 可选管理 API
│   └── admin/                  # 可选管理后台
├── veggieclaw/
│   ├── connectors/
│   │   ├── wechat/
│   │   ├── xiaohongshu/
│   │   ├── web/
│   │   └── media/
│   ├── ingestion/
│   ├── knowledge/
│   ├── generation/
│   ├── publishing/
│   ├── analytics/
│   ├── workflows/
│   ├── llm/
│   ├── storage/
│   └── models/
├── data/
│   ├── sqlite/
│   ├── raw/
│   └── derived/
└── scripts/
```

原因：

- 将采集、知识库、创作、发布拆开，便于 agent 独立实现
- `workflows/` 负责“流程编排”，避免业务逻辑散在脚本里
- `storage/` 统一处理 SQLite、文件、embedding 缓存

## 7. 对外接口设计

建议所有能力同时提供两种入口：

1. Python API
   - 供内部模块调用

2. CLI
   - 供 OpenClaw skill 和人工调试

示例命令：

```bash
veggieclaw collect wechat --account "素食星球"
veggieclaw collect web --url "https://..."
veggieclaw kb index --material-id xxx
veggieclaw write xiaohongshu --topic "高蛋白素食早餐"
veggieclaw publish xiaohongshu --draft-id xxx
veggieclaw metrics sync --platform xiaohongshu
```

如果后续接 Web Admin，再在 CLI 之上包装 HTTP API，而不是直接把业务逻辑塞进前端服务。

## 8. LLM 与 Prompt 设计

不建议把“写作能力”设计成单一 Prompt。建议做版本化 Prompt 系统：

- `prompt_templates`
  - `wechat_article/v1`
  - `xiaohongshu_note/v1`
  - `podcast_script/v1`
  - `video_script/v1`

每次创作记录：

- 使用了哪个 prompt 版本
- 使用了哪些素材
- 使用了哪个模型
- 最终效果如何

这样反馈层才能真正闭环。

## 9. 调度与状态机设计

建议任务统一建模为状态机，而不是零散脚本：

- `pending`
- `running`
- `succeeded`
- `failed`
- `retrying`
- `cancelled`
- `waiting_manual`

典型任务：

- 采集任务
- 素材清洗任务
- 知识索引任务
- 创作任务
- 发布任务
- 数据回收任务

MVP 可先用 SQLite + APScheduler 实现，无需一开始上 Celery/Redis。

## 10. 风险与应对

### 10.1 平台风控风险

- 小红书采集和发布都存在明显风控
- 微信登录态会失效

应对：

- 登录态集中管理
- 任务失败自动标记“需人工介入”
- 不把全链路建立在单一平台上

### 10.2 内容事实风险

- 营养学与健康领域容易产生不准确表述

应对：

- 将营养学内容作为“高风险内容”
- 创作后必须经过事实核验模块
- 对外发布时保留参考来源

### 10.3 自动化发布风险

- 无官方 API 的平台，RPA 稳定性较差

应对：

- 先实现“半自动发布”
- 保证草稿可人工接管
- 发布器单独模块化，避免污染核心知识库和创作逻辑

### 10.4 过早复杂化风险

- 过早引入向量库、消息队列、微服务，会增加维护负担

应对：

- MVP 用 SQLite、本地文件、单 worker
- 先跑通内容价值，再做技术扩张

## 11. 分阶段实施方案

## Phase 1：创作 MVP

目标：先让 VeggieClaw 能稳定产出内容。

交付项：

- SQLite 数据库初始化
- 基础知识数据导入机制
- 创作任务模型
- 微信长文 / 小红书笔记 prompt 模板
- 生成初稿 + 重写 + 风险检查链路

验收标准：

- 能输入主题，输出两种平台内容
- 每次生成结果有版本记录

## Phase 2：采集与知识库 MVP

目标：让创作不再只依赖手工输入。

交付项：

- 接入微信公众号文章采集
- 接入网页/RSS 采集
- 入库、去重、标签、全文检索
- 基础 chunk 与 embedding 流程

验收标准：

- 给定主题时，系统能自动召回 5-10 条相关素材用于创作

## Phase 3：小红书闭环

目标：完成“采集 -> 创作 -> 草稿发布”链路。

交付项：

- 小红书采集器
- 小红书内容模板优化
- Playwright 草稿发布器

验收标准：

- 可半自动完成一篇笔记的上架

## Phase 4：播客与音频

目标：把脚本扩展到音频内容。

交付项：

- 播客脚本模板
- TTS 接入
- 音频文件归档

## Phase 5：反馈与策略优化

目标：形成真正的增长闭环。

交付项：

- 内容表现数据回收
- 标题/风格/素材效果分析
- 选题推荐与 prompt 策略迭代

## 12. 近期开发建议

按当前仓库状态，建议下一步优先做 4 件事：

1. 建立 `SQLite` 数据库与最小表结构
2. 实现统一的 `material ingest` 流程，把微信采集结果正式入库
3. 实现第一版 `write xiaohongshu` 和 `write wechat` 创作命令
4. 建立 `task_runs` 与内容版本记录，保证后续可复盘

如果按“微信公众号抓取专项”继续细化，则建议下一步按以下顺序动手：

1. 固定 `wechat-article-exporter` 的启动方式
2. 跑通扫码登录和 `auth-key` 复用
3. 实现 `wechat search`
4. 实现 `wechat sync-index`
5. 再做 SQLite 入库

## 13. 结论

VeggieClaw 最适合的起步方式不是“直接做一个大而全平台”，而是：

- 用 Python + SQLite 跑通单机内容智能体
- 用现有 OpenClaw skill 先打通采集入口
- 把知识库、创作、发布做成清晰的独立模块
- 以“可人工接管的半自动系统”作为第一阶段产品形态

这样既能快速验证“素食理念内容智能体”是否有实际价值，也不会过早陷入重型基础设施的成本。
