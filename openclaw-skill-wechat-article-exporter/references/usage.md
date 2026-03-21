# Usage

## 1. 启动服务

```bash
python3 scripts/wechat_exporter_cli.py start-service --port 3100
```

默认会调用：

```bash
npm run dev -- --host 127.0.0.1 --port 3100
```

日志默认写到 `/tmp/wechat-article-exporter.log`。

## 2. 浏览器登录

服务启动后，在浏览器打开：

```text
http://127.0.0.1:3100
```

然后用微信扫码登录公众号后台。

登录成功后，可以通过以下任一方式继续调用：

- 请求头：`X-Auth-Key: <auth_key>`
- Cookie：`auth-key=<auth_key>`

## 3. 验证登录

```bash
python3 scripts/wechat_exporter_cli.py check-login --auth-key <auth_key>
```

## 4. 搜索公众号

```bash
python3 scripts/wechat_exporter_cli.py search-account --auth-key <auth_key> --keyword 半拿铁
```

## 5. 拉文章列表

```bash
python3 scripts/wechat_exporter_cli.py list-articles --auth-key <auth_key> --fakeid <fakeid> --begin 0 --size 10
```

## 6. 批量翻页

不断递增 `--begin`，直到返回结果为空即可。

例如：

```bash
python3 scripts/wechat_exporter_cli.py list-articles --auth-key <auth_key> --fakeid <fakeid> --begin 0 --size 10
python3 scripts/wechat_exporter_cli.py list-articles --auth-key <auth_key> --fakeid <fakeid> --begin 10 --size 10
python3 scripts/wechat_exporter_cli.py list-articles --auth-key <auth_key> --fakeid <fakeid> --begin 20 --size 10
```
