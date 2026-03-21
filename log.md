• 已开始正式落地 VeggieClaw 第一版代码骨架：

  - 新增 `veggieclaw` Python 包和 `scripts/veggieclaw` CLI 入口
  - 新增 SQLite 初始化能力，数据库路径为 `data/sqlite/veggieclaw.db`
  - 新增微信采集基础模块：
    - `wechat/service.py`
    - `wechat/client.py`
    - `wechat/storage.py`

• 当前已经可执行的命令：

  - `python3 scripts/veggieclaw db init`
  - `python3 scripts/veggieclaw wechat service start`
  - `python3 scripts/veggieclaw wechat auth status --auth-key <auth_key>`
  - `python3 scripts/veggieclaw wechat search --auth-key <auth_key> --keyword <name>`
  - `python3 scripts/veggieclaw wechat sync-index --auth-key <auth_key> --keyword <name>`

• 本轮已验证通过：

  - CLI 帮助输出正常
  - SQLite 初始化成功
  - 本地微信服务启动成功，当前默认接入 `http://127.0.0.1:3000`
  - 新增本地只读查看界面，可通过 `python3 scripts/veggieclaw viewer serve --port 8787` 启动，在浏览器查看文章列表、来源统计和任务状态

• 下一步最值得继续做的内容：

  - 跑通一次真实 `auth-key` 下的公众号搜索
  - 跑通一次完整的 `sync-index`
  - 将同步结果做更明确的任务日志和断点续跑

---

• 第二轮完善内容（Phase 1 内容创作链路）：

  **新增模块：**

  - `veggieclaw/llm/client.py` — 统一 LLM 接口，支持 Anthropic Claude 和 OpenAI 兼容端点
    纯 stdlib HTTP，无需额外依赖，通过 `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` 配置

  - `veggieclaw/knowledge/retrieval.py` — FTS5 全文检索知识库
    支持按平台/主题/受众过滤，降级 LIKE 搜索兼容旧数据

  - `veggieclaw/generation/inputs.py` — 三类宣发输入结构（DishPromoInput / StorePromoInput / CampaignPromoInput）
    对应产品方案 §13.1 / §13.2 / §13.3，支持 JSON 文件与命令行两种输入方式

  - `veggieclaw/generation/prompts.py` — 8 步生成流水线完整 Prompt 模板（对应 §17 / §24）
    包含：宣发角度提炼、季节食养适配、提纲、公众号正文、小红书改写、审核前检查

  - `veggieclaw/generation/pipeline.py` — GenerationPipeline 编排器
    7 步流水线：角度分析 → 知识检索 → 季节适配 → 提纲 → 正文 → 小红书改写 → 审核前检查
    所有中间结果自动入库（promo_tasks / content_projects / content_versions / content_reviews）

  - `veggieclaw/review/queue.py` — 人工审核队列（list / show / approve / reject / publish）

  - `veggieclaw/wechat/content_fetch.py` — 微信文章正文抓取
    通过 urllib + html.parser 提取 `js_content` 容器内容，写入 `clean_text` 和 `summary`
    支持批量处理、速率限制、断点续抓（只抓 clean_text 为空的记录）

  **DB 扩展（自动 migrate，幂等）：**

  - `materials_fts` — FTS5 虚拟表，含自动同步触发器
  - `material_labels` — 结构化标签（主题 / 受众 / 风格 / 质量分 / 食养关键词等）
  - `content_reviews` — 独立审核记录表
  - `promo_tasks` — 宣发任务与输入结构存档

  **新增 CLI 命令：**

  ```bash
  # 知识库
  veggieclaw kb search "韭菜春季"
  veggieclaw kb reindex
  veggieclaw kb label 42 --topic-primary 菜品介绍 --quality-score 0.8
  veggieclaw kb autolabel --limit 20          # LLM 自动批量打标

  # 微信文章正文补抓
  veggieclaw wechat fetch-content --limit 20 --delay-seconds 2.0

  # 内容生成（需 ANTHROPIC_API_KEY 或 OPENAI_API_KEY）
  veggieclaw write dish --input-file examples/dish_example.json --output-dir ./drafts
  veggieclaw write dish --dish-name "立春韭菜豆腐" --seasonal-context "立春" --platform both
  veggieclaw write store --input-file examples/store_example.json
  veggieclaw write campaign --input-file examples/campaign_example.json

  # 人工审核
  veggieclaw review list                          # 列出待审核草稿
  veggieclaw review show 3                        # 查看全文
  veggieclaw review approve 3 --reviewer 小明
  veggieclaw review reject 4 --notes "AI味太重，需重写" --issue-tags "AI味过重"
  veggieclaw review publish 3 --platform wechat
  ```

  **Viewer UI 更新：**

  - 主页（`/`）添加导航链接到内容创作页
  - 新增 `/content` 页面：审核队列、内容项目列表、草稿全文弹窗
  - 支持直接在浏览器里通过/退回草稿（POST /api/review/{id}/approve|reject）
  - 新增 API：`/api/content-overview` / `/api/review-queue` / `/api/content-projects` / `/api/draft/{id}`

  **输入模板：**

  - `examples/dish_example.json`
  - `examples/store_example.json`
  - `examples/campaign_example.json`

• 当前已验证：

  - 所有模块 import 正常，无语法错误
  - DB migrate 幂等，新表正常创建
  - CLI 参数解析正常（write / review / kb / wechat fetch-content）
  - write 命令缺少必填字段时有明确错误提示

• 下一步建议：

  1. 设置 `ANTHROPIC_API_KEY`，用 `examples/dish_example.json` 跑一次端到端生成测试
  2. 真实 sync-index 后执行 `wechat fetch-content`，验证正文提取效果
  3. 启动 `viewer serve`，在浏览器里体验 `/content` 审核界面
  4. 执行 `kb autolabel` 对已入库内容批量打标，完善知识库检索质量

---

• 第三轮：产品方案对齐与差距补齐（2026-03-21）

  **背景：**

  收到更新版 VeggieClaw v1 产品方案（MVP），明确定位为"素食理念传播是根本目标，门店宣发和品牌内容运营是 v1 落地手段"。对比现有代码发现对齐度约 85-90%，核心骨架已搭好，需补齐 5 处差距。

  **PRODUCT.md 更新：**

  - 替换为完整新方案（26 个章节），涵盖三类宣发能力、四类受众、8 步 Prompt 流水线、审核台、季节性模板、四季关键词库等
  - 定位从纯"素食理念传播"细化为 v1 阶段"门店宣发 + 品牌内容运营"

  **差距补齐：**

  1. **审核 5 项检查点显式建模**
     - `content_reviews` 表新增 5 个字段：`check_factual` / `check_platform_risk` / `check_ai_taste` / `check_brand_tone` / `check_title_hook`
     - `db.py` 增加 `_migrate_review_checkpoints()` 兼容已有数据库
     - `review/queue.py` 的 `approve_review()` / `reject_review()` 支持传入 `checkpoints` 字典

  2. **4 类 Audience 枚举化**
     - 新建 `veggieclaw/models.py`
     - 定义 `Audience`（入门素食者 / 健康导向 / 价值观导向 / 禅意佛学）
     - 同时定义 `ContentStyle`（6 类）、`ClaimType`（4 类）、`EvidenceLevel`（3 级）、`ReuseMode`（3 类）、`ReviewCheckpoint`（5 项）

  3. **业务对象 dataclass 封装**
     - `ContentTask` — 对应 content_projects + promo_tasks
     - `DraftContent` — 对应 content_versions
     - `PublishRecord` — 对应 publish_jobs
     - `FeedbackRecord` — 对应 performance_metrics
     - 均含 `from_row()` 类方法，可直接从 DB 查询结果构造

  4. **Step 1 素材清洗独立为 Prompt 步骤**
     - `prompts.py` 新增 `MATERIAL_CLEANUP_SYSTEM` / `MATERIAL_CLEANUP_USER`
     - `pipeline.py` 新增 `_cleanup_material()` 方法
     - 流水线从 7 步变为完整 8 步：素材清洗 → 宣发角度 → 知识召回 → 季节适配 → 提纲 → 正文 → 改写 → 审核前检查
     - 进度提示更新为 [1/8] ~ [8/8]

  **已验证：**

  - 所有模块 import 正常
  - DB migrate 在已有 13507 条 materials 的数据库上正常执行
  - 5 个新 checkpoint 字段成功添加，已有数据完好

• 下一步建议：

  1. 设置 `ANTHROPIC_API_KEY`，用 `examples/dish_example.json` 跑一次完整 8 步端到端生成测试
  2. 在审核流程中测试 checkpoints 传入（approve/reject 带 5 项检查结果）
  3. 真实 sync-index 后执行 `wechat fetch-content`，验证正文提取效果
  4. 启动 `viewer serve`，在浏览器里体验 `/content` 审核界面
  5. 执行 `kb autolabel` 对已入库内容批量打标，完善知识库检索质量
