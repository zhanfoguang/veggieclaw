from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import parse_qs, urlparse

from .config import DEFAULT_DB_PATH
from .db import connect, initialize


HTML_PAGE = """<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>VeggieClaw Viewer</title>
    <style>
      :root {
        --bg: #f5f1e8;
        --panel: rgba(255, 252, 245, 0.84);
        --panel-strong: #fffaf0;
        --line: rgba(58, 47, 36, 0.12);
        --text: #2c251d;
        --muted: #776b5f;
        --brand: #215732;
        --brand-soft: #dcefdc;
        --accent: #c76b31;
        --danger: #b3392f;
        --shadow: 0 18px 60px rgba(80, 59, 39, 0.12);
      }

      * {
        box-sizing: border-box;
      }

      body {
        margin: 0;
        font-family: "Avenir Next", "PingFang SC", "Hiragino Sans GB", sans-serif;
        color: var(--text);
        background:
          radial-gradient(circle at top left, rgba(199, 107, 49, 0.16), transparent 32%),
          radial-gradient(circle at top right, rgba(33, 87, 50, 0.14), transparent 28%),
          linear-gradient(180deg, #fbf7ef 0%, #f5f1e8 100%);
      }

      a {
        color: var(--brand);
      }

      .shell {
        max-width: 1280px;
        margin: 0 auto;
        padding: 32px 20px 56px;
      }

      .hero {
        display: grid;
        gap: 18px;
        padding: 28px;
        border: 1px solid var(--line);
        border-radius: 28px;
        background:
          linear-gradient(135deg, rgba(255, 250, 240, 0.92), rgba(255, 252, 245, 0.8)),
          repeating-linear-gradient(
            -45deg,
            rgba(33, 87, 50, 0.02),
            rgba(33, 87, 50, 0.02) 12px,
            transparent 12px,
            transparent 24px
          );
        box-shadow: var(--shadow);
      }

      .hero-top {
        display: flex;
        flex-wrap: wrap;
        gap: 16px;
        justify-content: space-between;
        align-items: flex-start;
      }

      h1 {
        margin: 0;
        font-size: clamp(28px, 4vw, 48px);
        line-height: 1;
        letter-spacing: -0.03em;
      }

      .subtitle {
        margin: 8px 0 0;
        color: var(--muted);
        max-width: 760px;
        font-size: 15px;
      }

      .status-pill {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 10px 14px;
        border-radius: 999px;
        border: 1px solid var(--line);
        background: rgba(255, 255, 255, 0.68);
        color: var(--muted);
        font-size: 14px;
      }

      .dot {
        width: 9px;
        height: 9px;
        border-radius: 999px;
        background: var(--accent);
        box-shadow: 0 0 0 5px rgba(199, 107, 49, 0.12);
      }

      .metrics {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
        gap: 14px;
      }

      .metric {
        padding: 18px 18px 16px;
        border-radius: 22px;
        border: 1px solid var(--line);
        background: rgba(255, 255, 255, 0.72);
      }

      .metric-label {
        color: var(--muted);
        font-size: 13px;
        margin-bottom: 10px;
      }

      .metric-value {
        font-size: clamp(26px, 4vw, 34px);
        font-weight: 700;
        letter-spacing: -0.03em;
      }

      .metric-note {
        margin-top: 8px;
        color: var(--muted);
        font-size: 13px;
      }

      .toolbar {
        margin-top: 22px;
        display: grid;
        grid-template-columns: minmax(220px, 1.3fr) repeat(4, minmax(120px, 0.7fr)) auto auto;
        gap: 12px;
      }

      .input,
      .select,
      .button {
        width: 100%;
        border: 1px solid var(--line);
        border-radius: 16px;
        padding: 14px 16px;
        background: rgba(255, 255, 255, 0.8);
        color: var(--text);
        font: inherit;
      }

      .button {
        background: var(--brand);
        color: #f8fff9;
        cursor: pointer;
        font-weight: 600;
      }

      .button.secondary {
        background: rgba(255, 255, 255, 0.8);
        color: var(--brand);
      }

      .button:hover {
        background: #184426;
      }

      .button.secondary:hover {
        background: rgba(220, 239, 220, 0.9);
      }

      .grid {
        margin-top: 20px;
        display: grid;
        grid-template-columns: 1.7fr 0.85fr;
        gap: 18px;
      }

      .panel {
        min-width: 0;
        padding: 20px;
        border-radius: 24px;
        border: 1px solid var(--line);
        background: var(--panel);
        box-shadow: var(--shadow);
        backdrop-filter: blur(10px);
      }

      .panel h2 {
        margin: 0 0 14px;
        font-size: 20px;
      }

      .panel-head {
        display: flex;
        justify-content: space-between;
        gap: 12px;
        align-items: baseline;
        margin-bottom: 14px;
      }

      .meta {
        color: var(--muted);
        font-size: 13px;
      }

      .article-list,
      .task-list,
      .source-list {
        display: grid;
        gap: 12px;
      }

      .article {
        padding: 16px;
        border-radius: 18px;
        border: 1px solid rgba(58, 47, 36, 0.08);
        background: var(--panel-strong);
      }

      .article-title {
        margin: 0 0 8px;
        font-size: 16px;
        line-height: 1.4;
      }

      .article-meta {
        display: flex;
        flex-wrap: wrap;
        gap: 8px 12px;
        color: var(--muted);
        font-size: 13px;
      }

      .source-row,
      .task {
        display: grid;
        gap: 8px;
        padding: 14px 16px;
        border-radius: 18px;
        border: 1px solid rgba(58, 47, 36, 0.08);
        background: var(--panel-strong);
      }

      .source-row-top,
      .task-top,
      .page-toolbar {
        display: flex;
        justify-content: space-between;
        gap: 12px;
        align-items: center;
      }

      .source-name,
      .task-key {
        font-weight: 600;
      }

      .count-badge,
      .task-status {
        padding: 6px 10px;
        border-radius: 999px;
        font-size: 12px;
        font-weight: 700;
        letter-spacing: 0.02em;
      }

      .count-badge {
        background: var(--brand-soft);
        color: var(--brand);
      }

      .task-status.running {
        background: rgba(199, 107, 49, 0.14);
        color: var(--accent);
      }

      .task-status.succeeded {
        background: rgba(33, 87, 50, 0.14);
        color: var(--brand);
      }

      .task-status.failed {
        background: rgba(179, 57, 47, 0.14);
        color: var(--danger);
      }

      .empty {
        padding: 26px 18px;
        border-radius: 18px;
        border: 1px dashed var(--line);
        color: var(--muted);
        text-align: center;
      }

      .footer-note {
        margin-top: 16px;
        color: var(--muted);
        font-size: 13px;
      }

      .pager {
        margin-top: 18px;
        display: flex;
        flex-wrap: wrap;
        gap: 10px;
        justify-content: space-between;
        align-items: center;
      }

      .pager-buttons {
        display: flex;
        flex-wrap: wrap;
        gap: 10px;
      }

      .pager .button {
        width: auto;
        min-width: 88px;
        padding: 12px 14px;
      }

      .button:disabled {
        opacity: 0.45;
        cursor: not-allowed;
      }

      .tagline {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 6px 10px;
        border-radius: 999px;
        background: rgba(255, 255, 255, 0.68);
        border: 1px solid var(--line);
        color: var(--muted);
        font-size: 12px;
      }

      @media (max-width: 1120px) {
        .toolbar {
          grid-template-columns: 1fr 1fr 1fr;
        }
      }

      @media (max-width: 900px) {
        .grid {
          grid-template-columns: 1fr;
        }

        .toolbar {
          grid-template-columns: 1fr;
        }

        .page-toolbar {
          flex-direction: column;
          align-items: flex-start;
        }
      }
    </style>
  </head>
  <body>
    <div class="shell">
      <section class="hero">
        <div class="hero-top">
          <div>
            <div class="status-pill">
              <span class="dot"></span>
              <span id="status-text">正在读取数据库...</span>
            </div>
            <h1>VeggieClaw Viewer</h1>
            <p class="subtitle">用浏览器直接浏览 SQLite 里的微信公众号文章，支持筛选、排序和分页查看。</p>
            <div style="margin-top:12px;display:flex;gap:10px;">
              <a href="/" style="display:inline-block;padding:8px 14px;border-radius:999px;background:var(--brand);color:#f8fff9;font-size:14px;font-weight:600;text-decoration:none;">素材库</a>
              <a href="/content" style="display:inline-block;padding:8px 14px;border-radius:999px;border:1px solid var(--line);background:rgba(255,255,255,0.68);color:var(--brand);font-size:14px;font-weight:600;text-decoration:none;">内容创作</a>
            </div>
          </div>
          <div class="meta" id="db-path">数据库: 加载中</div>
        </div>

        <div class="metrics" id="metrics"></div>

        <div class="toolbar">
          <input id="query" class="input" placeholder="搜索标题 / 作者，例如：抗炎、面包、米胖" />
          <select id="source" class="select">
            <option value="">全部公众号</option>
          </select>
          <select id="sort" class="select">
            <option value="published_desc">发布时间从新到旧</option>
            <option value="published_asc">发布时间从旧到新</option>
            <option value="created_desc">入库顺序从新到旧</option>
            <option value="created_asc">入库顺序从旧到新</option>
          </select>
          <select id="page-size" class="select">
            <option value="20">每页 20 条</option>
            <option value="50" selected>每页 50 条</option>
            <option value="100">每页 100 条</option>
            <option value="200">每页 200 条</option>
          </select>
          <button id="apply" class="button">应用筛选</button>
          <button id="reset" class="button secondary">重置</button>
        </div>
      </section>

      <section class="grid">
        <div class="panel">
          <div class="panel-head">
            <h2>文章列表</h2>
            <div class="meta" id="article-meta">加载中</div>
          </div>

          <div class="page-toolbar">
            <div class="tagline" id="page-summary">准备读取文章列表</div>
            <div class="meta" id="article-filter-meta"></div>
          </div>

          <div class="article-list" id="articles"></div>

          <div class="pager">
            <div class="meta" id="pager-meta"></div>
            <div class="pager-buttons">
              <button id="first-page" class="button secondary">首页</button>
              <button id="prev-page" class="button secondary">上一页</button>
              <button id="next-page" class="button secondary">下一页</button>
              <button id="last-page" class="button secondary">末页</button>
            </div>
          </div>

          <div class="footer-note">现在可以翻页浏览全部内容，列表也支持按来源、关键词和排序方式筛选。</div>
        </div>

        <div style="display:grid; gap:18px;">
          <div class="panel">
            <div class="panel-head">
              <h2>公众号来源</h2>
              <div class="meta" id="sources-meta"></div>
            </div>
            <div class="source-list" id="sources"></div>
          </div>

          <div class="panel">
            <div class="panel-head">
              <h2>同步任务</h2>
              <div class="meta" id="tasks-meta"></div>
            </div>
            <div class="task-list" id="tasks"></div>
          </div>
        </div>
      </section>
    </div>

    <script>
      const state = {
        tasksLimit: 10,
        query: "",
        sourceId: "",
        sort: "published_desc",
        pageSize: 50,
        page: 1,
      };

      const fmtNumber = (value) => new Intl.NumberFormat("zh-CN").format(value || 0);

      function renderMetrics(data) {
        const items = [
          { label: "微信文章", value: data.total_articles, note: "当前已写入 SQLite 的索引总数" },
          { label: "公众号来源", value: data.total_sources, note: "已建立来源记录的公众号数量" },
          { label: "运行中任务", value: data.running_tasks, note: "同步未结束时这里会持续大于 0" },
          { label: "最早文章", value: data.earliest_published_at || "-", note: "当前库里能追溯到的发布时间" },
        ];

        document.getElementById("metrics").innerHTML = items.map((item) => `
          <div class="metric">
            <div class="metric-label">${item.label}</div>
            <div class="metric-value">${item.value}</div>
            <div class="metric-note">${item.note}</div>
          </div>
        `).join("");
      }

      function renderSources(data) {
        const select = document.getElementById("source");
        const currentValue = state.sourceId;
        select.innerHTML = '<option value="">全部公众号</option>' + data.items.map((item) => `
          <option value="${item.id}">${item.name} (${fmtNumber(item.article_count)})</option>
        `).join("");
        select.value = currentValue;

        document.getElementById("sources-meta").textContent = `共 ${fmtNumber(data.count)} 个来源`;
        const root = document.getElementById("sources");
        if (!data.items.length) {
          root.innerHTML = '<div class="empty">还没有公众号来源</div>';
          return;
        }
        root.innerHTML = data.items.map((item) => `
          <div class="source-row">
            <div class="source-row-top">
              <div class="source-name">${item.name}</div>
              <div class="count-badge">${fmtNumber(item.article_count)} 篇</div>
            </div>
            <div class="meta">fakeid: ${item.account_identifier || "-"}</div>
          </div>
        `).join("");
      }

      function renderTasks(data) {
        document.getElementById("tasks-meta").textContent = `最近 ${fmtNumber(data.count)} 条`;
        const root = document.getElementById("tasks");
        if (!data.items.length) {
          root.innerHTML = '<div class="empty">还没有任务记录</div>';
          return;
        }
        root.innerHTML = data.items.map((item) => `
          <div class="task">
            <div class="task-top">
              <div class="task-key">${item.task_key || item.task_type}</div>
              <div class="task-status ${item.status}">${item.status}</div>
            </div>
            <div class="meta">${item.task_type}</div>
            <div class="meta">开始: ${item.started_at || "-"}${item.finished_at ? ` · 结束: ${item.finished_at}` : ""}</div>
            ${item.error_message ? `<div class="meta" style="color: var(--danger)">错误: ${item.error_message}</div>` : ""}
          </div>
        `).join("");
      }

      function renderArticles(data) {
        const totalPages = Math.max(1, Math.ceil((data.total_count || 0) / data.page_size));
        const start = data.total_count === 0 ? 0 : ((data.page - 1) * data.page_size + 1);
        const end = data.total_count === 0 ? 0 : (start + data.items.length - 1);

        document.getElementById("article-meta").textContent =
          `共 ${fmtNumber(data.total_count)} 条，当前显示 ${fmtNumber(start)}-${fmtNumber(end)} 条`;
        document.getElementById("page-summary").textContent =
          `第 ${fmtNumber(data.page)} / ${fmtNumber(totalPages)} 页`;
        document.getElementById("pager-meta").textContent =
          `每页 ${fmtNumber(data.page_size)} 条`;

        const filters = [];
        if (state.sourceId) {
          const sourceText = document.getElementById("source").selectedOptions[0]?.textContent || "";
          if (sourceText) filters.push(`来源: ${sourceText}`);
        }
        if (state.query) filters.push(`关键词: ${state.query}`);
        filters.push(`排序: ${document.getElementById("sort").selectedOptions[0].textContent}`);
        document.getElementById("article-filter-meta").textContent = filters.join(" · ");

        const root = document.getElementById("articles");
        if (!data.items.length) {
          root.innerHTML = '<div class="empty">没有匹配到文章，试试换个关键词、公众号或排序方式。</div>';
        } else {
          root.innerHTML = data.items.map((item) => `
            <article class="article">
              <h3 class="article-title"><a href="${item.url}" target="_blank" rel="noreferrer">${item.title}</a></h3>
              <div class="article-meta">
                <span>来源: ${item.source || "-"}</span>
                <span>作者: ${item.author || "-"}</span>
                <span>发布时间: ${item.published_at_readable || item.published_at || "-"}</span>
                <span>入库 ID: ${item.id}</span>
              </div>
            </article>
          `).join("");
        }

        document.getElementById("first-page").disabled = data.page <= 1;
        document.getElementById("prev-page").disabled = data.page <= 1;
        document.getElementById("next-page").disabled = data.page >= totalPages;
        document.getElementById("last-page").disabled = data.page >= totalPages;
      }

      async function loadJson(path) {
        const res = await fetch(path);
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        return res.json();
      }

      async function refresh() {
        const params = new URLSearchParams();
        params.set("limit", String(state.pageSize));
        params.set("page", String(state.page));
        params.set("sort", state.sort);
        if (state.query) params.set("q", state.query);
        if (state.sourceId) params.set("source_id", state.sourceId);

        document.getElementById("status-text").textContent = "正在刷新...";
        const [overview, sources, tasks, articles] = await Promise.all([
          loadJson("/api/overview"),
          loadJson("/api/sources"),
          loadJson(`/api/tasks?limit=${state.tasksLimit}`),
          loadJson(`/api/articles?${params.toString()}`),
        ]);

        const totalPages = Math.max(1, Math.ceil((articles.total_count || 0) / articles.page_size));
        if (state.page > totalPages) {
          state.page = totalPages;
          return refresh();
        }

        document.getElementById("db-path").textContent = `数据库: ${overview.db_path}`;
        document.getElementById("status-text").textContent = overview.running_tasks > 0
          ? `同步进行中，当前有 ${overview.running_tasks} 个运行中任务`
          : "当前没有运行中的同步任务";
        renderMetrics(overview);
        renderSources(sources);
        renderTasks(tasks);
        renderArticles(articles);
      }

      function applyFilters() {
        state.query = document.getElementById("query").value.trim();
        state.sourceId = document.getElementById("source").value;
        state.sort = document.getElementById("sort").value;
        state.pageSize = Number(document.getElementById("page-size").value);
        state.page = 1;
        refresh();
      }

      function resetFilters() {
        state.query = "";
        state.sourceId = "";
        state.sort = "published_desc";
        state.pageSize = 50;
        state.page = 1;
        document.getElementById("query").value = "";
        document.getElementById("source").value = "";
        document.getElementById("sort").value = state.sort;
        document.getElementById("page-size").value = String(state.pageSize);
        refresh();
      }

      document.getElementById("apply").addEventListener("click", applyFilters);
      document.getElementById("reset").addEventListener("click", resetFilters);
      document.getElementById("query").addEventListener("keydown", (event) => {
        if (event.key === "Enter") applyFilters();
      });
      document.getElementById("sort").addEventListener("change", applyFilters);
      document.getElementById("page-size").addEventListener("change", applyFilters);
      document.getElementById("source").addEventListener("change", applyFilters);

      document.getElementById("first-page").addEventListener("click", () => {
        if (state.page === 1) return;
        state.page = 1;
        refresh();
      });

      document.getElementById("prev-page").addEventListener("click", () => {
        if (state.page === 1) return;
        state.page -= 1;
        refresh();
      });

      document.getElementById("next-page").addEventListener("click", () => {
        state.page += 1;
        refresh();
      });

      document.getElementById("last-page").addEventListener("click", async () => {
        const params = new URLSearchParams();
        params.set("limit", String(state.pageSize));
        params.set("page", "1");
        params.set("sort", state.sort);
        if (state.query) params.set("q", state.query);
        if (state.sourceId) params.set("source_id", state.sourceId);
        const articles = await loadJson(`/api/articles?${params.toString()}`);
        state.page = Math.max(1, Math.ceil((articles.total_count || 0) / articles.page_size));
        refresh();
      });

      refresh();
      window.setInterval(refresh, 10000);
    </script>
  </body>
</html>
"""


HTML_CONTENT_PAGE = """<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>VeggieClaw · 内容创作</title>
    <style>
      :root {
        --bg: #f5f1e8; --panel: rgba(255,252,245,0.84); --panel-strong: #fffaf0;
        --line: rgba(58,47,36,0.12); --text: #2c251d; --muted: #776b5f;
        --brand: #215732; --brand-soft: #dcefdc; --accent: #c76b31;
        --danger: #b3392f; --shadow: 0 18px 60px rgba(80,59,39,0.12);
      }
      * { box-sizing: border-box; }
      body { margin:0; font-family:"Avenir Next","PingFang SC","Hiragino Sans GB",sans-serif; color:var(--text);
        background: radial-gradient(circle at top left,rgba(199,107,49,0.16),transparent 32%),
          radial-gradient(circle at top right,rgba(33,87,50,0.14),transparent 28%),
          linear-gradient(180deg,#fbf7ef 0%,#f5f1e8 100%); }
      a { color: var(--brand); }
      .shell { max-width:1280px; margin:0 auto; padding:32px 20px 56px; }
      .hero { display:grid; gap:18px; padding:28px; border:1px solid var(--line);
        border-radius:28px; background:linear-gradient(135deg,rgba(255,250,240,0.92),rgba(255,252,245,0.8));
        box-shadow:var(--shadow); }
      .hero-top { display:flex; flex-wrap:wrap; gap:16px; justify-content:space-between; align-items:flex-start; }
      h1 { margin:0; font-size:clamp(28px,4vw,48px); line-height:1; letter-spacing:-0.03em; }
      .subtitle { margin:8px 0 0; color:var(--muted); font-size:15px; }
      .nav-links { display:flex; gap:12px; flex-wrap:wrap; margin-top:4px; }
      .nav-link { display:inline-block; padding:8px 14px; border-radius:999px;
        border:1px solid var(--line); background:rgba(255,255,255,0.68); color:var(--brand);
        font-size:14px; text-decoration:none; font-weight:600; }
      .nav-link.active { background:var(--brand); color:#f8fff9; }
      .metrics { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:14px; }
      .metric { padding:18px 18px 16px; border-radius:22px; border:1px solid var(--line); background:rgba(255,255,255,0.72); }
      .metric-label { color:var(--muted); font-size:13px; margin-bottom:10px; }
      .metric-value { font-size:clamp(26px,4vw,34px); font-weight:700; letter-spacing:-0.03em; }
      .metric-note { margin-top:8px; color:var(--muted); font-size:13px; }
      .toolbar { margin-top:18px; display:flex; flex-wrap:wrap; gap:10px; }
      .select,.button { border:1px solid var(--line); border-radius:16px; padding:12px 16px;
        background:rgba(255,255,255,0.8); color:var(--text); font:inherit; cursor:pointer; }
      .button { background:var(--brand); color:#f8fff9; font-weight:600; border:none; }
      .button:hover { background:#184426; }
      .button.secondary { background:rgba(255,255,255,0.8); color:var(--brand); border:1px solid var(--line); }
      .button.secondary:hover { background:rgba(220,239,220,0.9); }
      .button.danger { background:var(--danger); color:#fff; border:none; }
      .grid { margin-top:20px; display:grid; grid-template-columns:1.7fr 0.85fr; gap:18px; }
      .panel { min-width:0; padding:20px; border-radius:24px; border:1px solid var(--line);
        background:var(--panel); box-shadow:var(--shadow); backdrop-filter:blur(10px); }
      .panel h2 { margin:0 0 14px; font-size:20px; }
      .panel-head { display:flex; justify-content:space-between; gap:12px; align-items:baseline; margin-bottom:14px; }
      .meta { color:var(--muted); font-size:13px; }
      .item-list { display:grid; gap:10px; }
      .item-card { padding:16px; border-radius:18px; border:1px solid rgba(58,47,36,0.08);
        background:var(--panel-strong); }
      .item-title { margin:0 0 6px; font-size:16px; line-height:1.4; font-weight:600; }
      .item-meta { display:flex; flex-wrap:wrap; gap:8px 12px; color:var(--muted); font-size:13px; margin-bottom:8px; }
      .item-preview { color:var(--muted); font-size:13px; line-height:1.6; }
      .item-actions { display:flex; gap:8px; margin-top:10px; flex-wrap:wrap; }
      .badge { display:inline-block; padding:4px 10px; border-radius:999px; font-size:12px; font-weight:700; }
      .badge-pending { background:rgba(199,107,49,0.14); color:var(--accent); }
      .badge-approved { background:rgba(33,87,50,0.14); color:var(--brand); }
      .badge-rejected { background:rgba(179,57,47,0.14); color:var(--danger); }
      .badge-draft { background:rgba(100,100,100,0.1); color:var(--muted); }
      .empty { padding:26px 18px; border-radius:18px; border:1px dashed var(--line);
        color:var(--muted); text-align:center; }
      .pager { margin-top:16px; display:flex; justify-content:space-between; gap:10px; flex-wrap:wrap; align-items:center; }
      .modal-overlay { display:none; position:fixed; inset:0; background:rgba(0,0,0,0.4);
        backdrop-filter:blur(4px); z-index:100; align-items:center; justify-content:center; }
      .modal-overlay.open { display:flex; }
      .modal { background:var(--panel-strong); border-radius:24px; padding:28px; max-width:840px;
        width:90vw; max-height:90vh; overflow-y:auto; box-shadow:0 32px 80px rgba(0,0,0,0.2); }
      .modal h3 { margin:0 0 16px; }
      .modal-body { font-size:14px; line-height:1.8; white-space:pre-wrap; word-break:break-word;
        background:rgba(0,0,0,0.03); padding:16px; border-radius:12px; max-height:60vh; overflow-y:auto; }
      .modal-foot { display:flex; gap:10px; margin-top:16px; justify-content:flex-end; }
      @media(max-width:900px) { .grid { grid-template-columns:1fr; } }
    </style>
  </head>
  <body>
    <div class="shell">
      <section class="hero">
        <div class="hero-top">
          <div>
            <h1>内容创作</h1>
            <p class="subtitle">查看 AI 生成的草稿，进行人工审核，标记可发布内容。</p>
          </div>
          <div id="db-path" class="meta">数据库: 加载中</div>
        </div>
        <div class="nav-links">
          <a href="/" class="nav-link">素材库</a>
          <a href="/content" class="nav-link active">内容创作</a>
        </div>
        <div class="metrics" id="metrics"></div>
      </section>

      <section class="grid">
        <div class="panel">
          <div class="panel-head">
            <h2>审核队列</h2>
            <div style="display:flex;gap:8px;align-items:center;">
              <select id="status-filter" class="select" style="padding:8px 12px;font-size:13px;">
                <option value="pending_review">待审核</option>
                <option value="approved">已通过</option>
                <option value="rejected">已退回</option>
              </select>
              <div class="meta" id="review-meta"></div>
            </div>
          </div>
          <div class="item-list" id="review-list"></div>
          <div class="pager">
            <div class="meta" id="pager-meta"></div>
            <div style="display:flex;gap:8px;">
              <button id="prev-page" class="button secondary">上一页</button>
              <button id="next-page" class="button secondary">下一页</button>
            </div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head"><h2>最近创作项目</h2></div>
          <div class="item-list" id="project-list"></div>
        </div>
      </section>
    </div>

    <!-- Draft modal -->
    <div class="modal-overlay" id="draft-modal">
      <div class="modal">
        <h3 id="modal-title">草稿内容</h3>
        <div class="meta" id="modal-meta" style="margin-bottom:12px;"></div>
        <div class="modal-body" id="modal-body"></div>
        <div class="modal-foot">
          <button class="button secondary" onclick="closeModal()">关闭</button>
        </div>
      </div>
    </div>

    <script>
      const state = { page: 1, pageSize: 15, status: 'pending_review' };

      async function loadJson(path) {
        const res = await fetch(path);
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.json();
      }

      function badge(status) {
        const map = { pending_review:'badge-pending', approved:'badge-approved',
          rejected:'badge-rejected', draft:'badge-draft' };
        const labels = { pending_review:'待审核', approved:'已通过', rejected:'已退回', draft:'草稿' };
        return `<span class="badge ${map[status] || 'badge-draft'}">${labels[status] || status}</span>`;
      }

      function renderMetrics(data) {
        const items = [
          { label:'待审核草稿', value: data.pending_count, note:'等待人工审核的内容版本' },
          { label:'已通过', value: data.approved_count, note:'审核通过，可准备发布' },
          { label:'创作项目', value: data.project_count, note:'已创建的内容项目总数' },
          { label:'本月生成', value: data.this_month_count, note:'本月产出的内容版本数' },
        ];
        document.getElementById('metrics').innerHTML = items.map(i => `
          <div class="metric">
            <div class="metric-label">${i.label}</div>
            <div class="metric-value">${i.value}</div>
            <div class="metric-note">${i.note}</div>
          </div>`).join('');
      }

      function renderReviews(data) {
        document.getElementById('review-meta').textContent = `共 ${data.total} 条`;
        const totalPages = Math.max(1, Math.ceil(data.total / state.pageSize));
        document.getElementById('pager-meta').textContent = `第 ${state.page}/${totalPages} 页`;
        document.getElementById('prev-page').disabled = state.page <= 1;
        document.getElementById('next-page').disabled = state.page >= totalPages;

        const root = document.getElementById('review-list');
        if (!data.items.length) {
          root.innerHTML = '<div class="empty">没有符合条件的内容</div>';
          return;
        }
        root.innerHTML = data.items.map(item => `
          <div class="item-card">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
              <div class="item-title">${item.title || '（无标题）'}</div>
              ${badge(item.review_status)}
            </div>
            <div class="item-meta">
              <span>平台: ${item.platform || '-'}</span>
              <span>版本 #${item.version_id}</span>
              <span>项目: ${item.topic || '-'}</span>
              <span>创建: ${(item.queued_at||'').replace('T',' ').substring(0,16)}</span>
            </div>
            ${item.body_preview ? `<div class="item-preview">${item.body_preview.replace(/</g,'&lt;')}…</div>` : ''}
            ${item.review_notes ? `<div class="meta" style="margin-top:6px;color:var(--danger)">审核意见: ${item.review_notes}</div>` : ''}
            ${item.issue_tags ? `<div class="meta" style="margin-top:4px;">问题: ${item.issue_tags}</div>` : ''}
            <div class="item-actions">
              <button class="button secondary" style="padding:8px 12px;font-size:13px;" onclick="showDraft(${item.version_id})">查看全文</button>
              ${item.review_status === 'pending_review' ? `
                <button class="button" style="padding:8px 12px;font-size:13px;background:var(--brand);" onclick="approveItem(${item.version_id})">通过</button>
                <button class="button danger" style="padding:8px 12px;font-size:13px;" onclick="rejectItem(${item.version_id})">退回</button>
              ` : ''}
            </div>
          </div>`).join('');
      }

      function renderProjects(data) {
        const root = document.getElementById('project-list');
        if (!data.items.length) {
          root.innerHTML = '<div class="empty">还没有内容项目</div>';
          return;
        }
        root.innerHTML = data.items.map(item => `
          <div class="item-card">
            <div class="item-title">${item.topic}</div>
            <div class="item-meta">
              <span>平台: ${item.platform}</span>
              <span>版本数: ${item.version_count}</span>
              <span>${(item.created_at||'').substring(0,10)}</span>
            </div>
          </div>`).join('');
      }

      async function refresh() {
        const params = new URLSearchParams({ status: state.status, page: state.page, limit: state.pageSize });
        const [overview, reviews, projects] = await Promise.all([
          loadJson('/api/content-overview'),
          loadJson('/api/review-queue?' + params),
          loadJson('/api/content-projects?limit=10'),
        ]);
        document.getElementById('db-path').textContent = 'db: ' + (overview.db_path||'').split('/').pop();
        renderMetrics(overview);
        renderReviews(reviews);
        renderProjects(projects);
      }

      async function showDraft(versionId) {
        const data = await loadJson('/api/draft/' + versionId);
        document.getElementById('modal-title').textContent = data.title || '草稿内容';
        document.getElementById('modal-meta').textContent =
          `平台: ${data.platform} · 版本 #${data.version_id} · ${(data.created_at||'').substring(0,16)}`;
        document.getElementById('modal-body').textContent = data.body || '（内容为空）';
        document.getElementById('draft-modal').classList.add('open');
      }

      function closeModal() {
        document.getElementById('draft-modal').classList.remove('open');
      }

      async function approveItem(id) {
        await fetch('/api/review/' + id + '/approve', { method: 'POST' });
        refresh();
      }

      async function rejectItem(id) {
        const notes = prompt('退回原因（必填）：');
        if (!notes) return;
        await fetch('/api/review/' + id + '/reject', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ notes }),
        });
        refresh();
      }

      document.getElementById('status-filter').addEventListener('change', e => {
        state.status = e.target.value;
        state.page = 1;
        refresh();
      });
      document.getElementById('prev-page').addEventListener('click', () => {
        if (state.page > 1) { state.page--; refresh(); }
      });
      document.getElementById('next-page').addEventListener('click', () => {
        state.page++;
        refresh();
      });
      document.getElementById('draft-modal').addEventListener('click', e => {
        if (e.target === e.currentTarget) closeModal();
      });

      refresh();
    </script>
  </body>
</html>
"""


SORT_OPTIONS: Dict[str, str] = {
    "published_desc": "CAST(COALESCE(NULLIF(m.published_at, ''), '0') AS INTEGER) DESC, m.id DESC",
    "published_asc": "CAST(COALESCE(NULLIF(m.published_at, ''), '0') AS INTEGER) ASC, m.id ASC",
    "created_desc": "m.id DESC",
    "created_asc": "m.id ASC",
}


def _read_overview(db_path: Path) -> Dict[str, Any]:
    with connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_articles,
                COUNT(DISTINCT source_id) AS total_sources,
                MIN(datetime(CAST(COALESCE(NULLIF(published_at, ''), '0') AS integer), 'unixepoch')) AS earliest_published_at,
                MAX(datetime(CAST(COALESCE(NULLIF(published_at, ''), '0') AS integer), 'unixepoch')) AS latest_published_at
            FROM materials
            WHERE platform = 'wechat'
            """
        ).fetchone()
        running_row = conn.execute(
            """
            SELECT COUNT(*) AS running_tasks
            FROM task_runs
            WHERE status = 'running'
            """
        ).fetchone()

    return {
        "ok": True,
        "db_path": str(db_path),
        "total_articles": row["total_articles"] if row else 0,
        "total_sources": row["total_sources"] if row else 0,
        "earliest_published_at": row["earliest_published_at"] if row else None,
        "latest_published_at": row["latest_published_at"] if row else None,
        "running_tasks": running_row["running_tasks"] if running_row else 0,
    }


def _read_sources(db_path: Path) -> Dict[str, Any]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                s.id,
                s.name,
                s.account_identifier,
                COUNT(m.id) AS article_count
            FROM sources s
            LEFT JOIN materials m ON m.source_id = s.id AND m.platform = 'wechat'
            WHERE s.type = 'wechat'
            GROUP BY s.id, s.name, s.account_identifier
            ORDER BY article_count DESC, s.id DESC
            """
        ).fetchall()

    return {
        "ok": True,
        "count": len(rows),
        "items": [dict(row) for row in rows],
    }


def _read_tasks(db_path: Path, limit: int) -> Dict[str, Any]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                id,
                task_type,
                task_key,
                status,
                error_message,
                started_at,
                finished_at
            FROM task_runs
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return {
        "ok": True,
        "count": len(rows),
        "items": [dict(row) for row in rows],
    }


def _read_articles(
    db_path: Path,
    *,
    limit: int,
    page: int,
    source_id: str | None = None,
    query: str | None = None,
    sort: str = "published_desc",
) -> Dict[str, Any]:
    where_sql = ["m.platform = 'wechat'"]
    params: List[Any] = []

    if source_id:
        where_sql.append("m.source_id = ?")
        params.append(source_id)

    if query:
        where_sql.append("(m.title LIKE ? OR COALESCE(m.author, '') LIKE ?)")
        pattern = f"%{query}%"
        params.extend([pattern, pattern])

    where_clause = " AND ".join(where_sql)
    order_by = SORT_OPTIONS.get(sort, SORT_OPTIONS["published_desc"])
    offset = max(page - 1, 0) * limit

    with connect(db_path) as conn:
        total_row = conn.execute(
            f"""
            SELECT COUNT(*) AS total_count
            FROM materials m
            LEFT JOIN sources s ON s.id = m.source_id
            WHERE {where_clause}
            """,
            tuple(params),
        ).fetchone()

        rows = conn.execute(
            f"""
            SELECT
                m.id,
                s.name AS source,
                m.title,
                m.author,
                m.published_at,
                datetime(CAST(COALESCE(NULLIF(m.published_at, ''), '0') AS integer), 'unixepoch') AS published_at_readable,
                m.url
            FROM materials m
            LEFT JOIN sources s ON s.id = m.source_id
            WHERE {where_clause}
            ORDER BY {order_by}
            LIMIT ?
            OFFSET ?
            """,
            tuple(params + [limit, offset]),
        ).fetchall()

    total_count = total_row["total_count"] if total_row else 0
    total_pages = max((total_count + limit - 1) // limit, 1)

    return {
        "ok": True,
        "count": len(rows),
        "total_count": total_count,
        "page": page,
        "page_size": limit,
        "total_pages": total_pages,
        "sort": sort,
        "items": [dict(row) for row in rows],
    }


def _read_content_overview(db_path: Path) -> Dict[str, Any]:
    with connect(db_path) as conn:
        pending = conn.execute(
            "SELECT COUNT(*) AS c FROM content_reviews WHERE review_status = 'pending_review'"
        ).fetchone()
        approved = conn.execute(
            "SELECT COUNT(*) AS c FROM content_reviews WHERE review_status = 'approved'"
        ).fetchone()
        projects = conn.execute(
            "SELECT COUNT(*) AS c FROM content_projects"
        ).fetchone()
        this_month = conn.execute(
            """
            SELECT COUNT(*) AS c FROM content_versions
            WHERE strftime('%Y-%m', created_at) = strftime('%Y-%m', 'now')
            """
        ).fetchone()
    return {
        "ok": True,
        "db_path": str(db_path),
        "pending_count": pending["c"] if pending else 0,
        "approved_count": approved["c"] if approved else 0,
        "project_count": projects["c"] if projects else 0,
        "this_month_count": this_month["c"] if this_month else 0,
    }


def _read_review_queue(
    db_path: Path,
    *,
    status: str = "pending_review",
    page: int = 1,
    limit: int = 15,
) -> Dict[str, Any]:
    offset = max(page - 1, 0) * limit
    with connect(db_path) as conn:
        total_row = conn.execute(
            "SELECT COUNT(*) AS c FROM content_reviews cr WHERE cr.review_status = ?",
            (status,),
        ).fetchone()
        rows = conn.execute(
            """
            SELECT
                cv.id AS version_id,
                cv.project_id,
                cv.version_no,
                cv.title,
                SUBSTR(cv.body, 1, 150) AS body_preview,
                cv.status,
                cv.created_at,
                cp.topic,
                cp.platform,
                cr.review_status,
                cr.review_notes,
                cr.issue_tags,
                cr.reviewed_at,
                cr.created_at AS queued_at
            FROM content_reviews cr
            JOIN content_versions cv ON cv.id = cr.content_version_id
            JOIN content_projects cp ON cp.id = cv.project_id
            WHERE cr.review_status = ?
            ORDER BY cr.created_at DESC
            LIMIT ? OFFSET ?
            """,
            (status, limit, offset),
        ).fetchall()
    total = total_row["c"] if total_row else 0
    return {
        "ok": True,
        "total": total,
        "page": page,
        "page_size": limit,
        "items": [dict(r) for r in rows],
    }


def _read_content_projects(db_path: Path, *, limit: int = 10) -> Dict[str, Any]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                cp.id,
                cp.topic,
                cp.platform,
                cp.target_audience,
                cp.status,
                cp.created_at,
                COUNT(cv.id) AS version_count
            FROM content_projects cp
            LEFT JOIN content_versions cv ON cv.project_id = cp.id
            GROUP BY cp.id
            ORDER BY cp.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return {"ok": True, "count": len(rows), "items": [dict(r) for r in rows]}


def _read_draft(db_path: Path, version_id: int) -> Optional[Dict[str, Any]]:
    with connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                cv.id AS version_id,
                cv.title,
                cv.body,
                cv.version_no,
                cv.model_name,
                cv.status,
                cv.created_at,
                cp.topic,
                cp.platform,
                cr.review_status,
                cr.review_notes
            FROM content_versions cv
            JOIN content_projects cp ON cp.id = cv.project_id
            LEFT JOIN content_reviews cr ON cr.content_version_id = cv.id
            WHERE cv.id = ?
            """,
            (version_id,),
        ).fetchone()
    if row is None:
        return None
    return dict(row)


def _do_review_action(
    db_path: Path, version_id: int, action: str, notes: str = ""
) -> Dict[str, Any]:
    from .db import update_content_review

    with connect(db_path) as conn:
        if action == "approve":
            update_content_review(
                conn, content_version_id=version_id, review_status="approved"
            )
            conn.execute(
                "UPDATE content_versions SET status = 'approved' WHERE id = ?", (version_id,)
            )
        elif action == "reject":
            update_content_review(
                conn,
                content_version_id=version_id,
                review_status="rejected",
                review_notes=notes,
            )
            conn.execute(
                "UPDATE content_versions SET status = 'rejected' WHERE id = ?", (version_id,)
            )
        conn.commit()
    return {"ok": True, "action": action, "version_id": version_id}


def serve_ui(
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    db_path: Path = DEFAULT_DB_PATH,
) -> None:
    initialize(db_path)
    server = ThreadingHTTPServer((host, port), _build_handler(db_path))
    print(
        json.dumps(
            {
                "ok": True,
                "url": f"http://{host}:{port}",
                "db_path": str(db_path),
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _build_handler(db_path: Path):
    import re as _re

    class ViewerHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

            if path == "/":
                self._send_html(HTML_PAGE)
                return

            if path == "/content":
                self._send_html(HTML_CONTENT_PAGE)
                return

            if path == "/api/overview":
                self._send_json(_read_overview(db_path))
                return

            if path == "/api/sources":
                self._send_json(_read_sources(db_path))
                return

            if path == "/api/tasks":
                limit = _positive_int(query.get("limit", ["10"])[0], default=10, maximum=100)
                self._send_json(_read_tasks(db_path, limit))
                return

            if path == "/api/articles":
                limit = _positive_int(query.get("limit", ["50"])[0], default=50, maximum=200)
                page = _positive_int(query.get("page", ["1"])[0], default=1)
                source_id = query.get("source_id", [""])[0] or None
                keyword = query.get("q", [""])[0].strip() or None
                sort = query.get("sort", ["published_desc"])[0]
                self._send_json(
                    _read_articles(
                        db_path,
                        limit=limit,
                        page=page,
                        source_id=source_id,
                        query=keyword,
                        sort=sort,
                    )
                )
                return

            if path == "/api/content-overview":
                self._send_json(_read_content_overview(db_path))
                return

            if path == "/api/review-queue":
                status = query.get("status", ["pending_review"])[0]
                page = _positive_int(query.get("page", ["1"])[0], default=1)
                limit = _positive_int(query.get("limit", ["15"])[0], default=15, maximum=50)
                self._send_json(_read_review_queue(db_path, status=status, page=page, limit=limit))
                return

            if path == "/api/content-projects":
                limit = _positive_int(query.get("limit", ["10"])[0], default=10, maximum=50)
                self._send_json(_read_content_projects(db_path, limit=limit))
                return

            m = _re.match(r"^/api/draft/(\d+)$", path)
            if m:
                version_id = int(m.group(1))
                draft = _read_draft(db_path, version_id)
                if draft is None:
                    self.send_error(HTTPStatus.NOT_FOUND, "Draft not found")
                else:
                    self._send_json(draft)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

        def do_POST(self) -> None:  # noqa: N802
            import json as _json

            parsed = urlparse(self.path)
            path = parsed.path
            m = _re.match(r"^/api/review/(\d+)/(approve|reject)$", path)
            if m:
                version_id = int(m.group(1))
                action = m.group(2)
                notes = ""
                if action == "reject":
                    length = int(self.headers.get("Content-Length", 0))
                    if length:
                        try:
                            body = _json.loads(self.rfile.read(length).decode("utf-8"))
                            notes = body.get("notes", "")
                        except Exception:
                            pass
                result = _do_review_action(db_path, version_id, action, notes)
                self._send_json(result)
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_html(self, html: str) -> None:
            body = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ViewerHandler


def _positive_int(value: str, *, default: int, maximum: int | None = None) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    if parsed < 1:
        parsed = default
    if maximum is not None:
        parsed = min(parsed, maximum)
    return parsed
