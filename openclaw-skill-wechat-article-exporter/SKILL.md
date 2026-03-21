---
name: wechat-article-exporter
description: 私有部署并调用 wechat-article-exporter，完成微信公众号扫码登录、auth-key 校验、公众号搜索和历史文章列表抓取。适合“抓某个公众号全部文章，且不走搜狗搜索”的任务。
---

# WeChat Article Exporter

当用户想要抓取某个公众号的历史文章，而且明确要走公众号后台链路而不是搜狗搜索时，使用这个技能。

## Goal

把本地 `wechat-article-exporter` 服务当作一个可复用后端来用，重点覆盖：
- 启动本地服务
- 检查登录状态
- 搜索公众号
- 拉取公众号文章列表

## Default Workflow

1. 先确认服务目录存在：`/Users/zfg/.openclaw/services/wechat-article-exporter`
2. 用 `scripts/wechat_exporter_cli.py start-service` 启动本地服务
3. 引导用户在浏览器里完成扫码登录
4. 拿到 `auth-key` 后，用 `check-login` 验证是否可用
5. 用 `search-account` 搜公众号
6. 用 `list-articles` 分页拉文章

## Commands

```bash
python3 scripts/wechat_exporter_cli.py start-service --port 3100
python3 scripts/wechat_exporter_cli.py check-login --auth-key <auth_key>
python3 scripts/wechat_exporter_cli.py search-account --auth-key <auth_key> --keyword 半拿铁
python3 scripts/wechat_exporter_cli.py list-articles --auth-key <auth_key> --fakeid <fakeid> --begin 0 --size 10
```

## Login Notes

- 本技能依赖微信扫码登录，不能绕过登录态。
- `auth-key` 有效期通常不超过 4 天。
- 如果用户已经在浏览器里登录过该服务，可直接从请求头 `X-Auth-Key` 或 Cookie `auth-key` 继续调用。

## Output Rules

- 搜公众号时优先返回 `nickname`、`fakeid`、`alias`。
- 拉文章列表时优先返回 `title`、`link`、`create_time`、`author_name`。
- 若接口返回“未登录或登录已过期”，明确提示用户重新扫码。

## References

- 登录与调用说明：`references/usage.md`

## Do Not

- 不要把“服务已启动”和“微信已登录”混为一谈。
- 不要声称数据来自搜狗或公开搜索；这里走的是公众号后台接口链路。
