#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_BASE_URL = "http://127.0.0.1:3100"
DEFAULT_REPO_DIR = "/Users/zfg/.openclaw/services/wechat-article-exporter"
DEFAULT_LOG_FILE = "/tmp/wechat-article-exporter.log"


def http_json(url, *, method="GET", headers=None, data=None, timeout=15):
    req = urllib.request.Request(url, method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    if data is not None:
        encoded = urllib.parse.urlencode(data).encode("utf-8")
        req.data = encoded
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body)


def build_headers(auth_key=None):
    headers = {"Accept": "application/json"}
    if auth_key:
        headers["X-Auth-Key"] = auth_key
    return headers


def wait_ready(base_url, timeout=60):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base_url, timeout=5) as resp:
                if resp.status < 500:
                    return True
        except Exception as exc:
            last_error = exc
            time.sleep(1)
    raise RuntimeError(f"service not ready: {last_error}")


def cmd_start_service(args):
    if not os.path.isdir(args.repo_dir):
      raise SystemExit(f"repo directory not found: {args.repo_dir}")

    command = [
        "npm",
        "run",
        "dev",
        "--",
        "--host",
        args.host,
        "--port",
        str(args.port),
    ]
    env = os.environ.copy()
    if args.debug_mp_request:
        env["NUXT_DEBUG_MP_REQUEST"] = "true"

    if args.foreground:
        os.execvpe(command[0], command, env)

    with open(args.log_file, "ab") as log_fp:
        process = subprocess.Popen(
            command,
            cwd=args.repo_dir,
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
    try:
        wait_ready(f"http://{args.host}:{args.port}", timeout=args.timeout)
    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "pid": process.pid,
                    "log_file": args.log_file,
                    "error": str(exc),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        raise SystemExit(1)

    print(
        json.dumps(
            {
                "ok": True,
                "pid": process.pid,
                "base_url": f"http://{args.host}:{args.port}",
                "log_file": args.log_file,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def cmd_check_login(args):
    url = f"{args.base_url}/api/web/mp/info"
    try:
        data = http_json(url, headers=build_headers(args.auth_key))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"http error: {exc.code}")
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_search_account(args):
    query = urllib.parse.urlencode(
        {"keyword": args.keyword, "begin": args.begin, "size": args.size}
    )
    url = f"{args.base_url}/api/public/v1/account?{query}"
    data = http_json(url, headers=build_headers(args.auth_key))
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_list_articles(args):
    query = {
        "fakeid": args.fakeid,
        "begin": args.begin,
        "size": args.size,
    }
    if args.keyword:
        query["keyword"] = args.keyword
    url = f"{args.base_url}/api/public/v1/article?{urllib.parse.urlencode(query)}"
    data = http_json(url, headers=build_headers(args.auth_key))
    print(json.dumps(data, ensure_ascii=False, indent=2))


def build_parser():
    parser = argparse.ArgumentParser(description="CLI for local wechat-article-exporter service")
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser("start-service", help="start local nuxt service")
    start.add_argument("--repo-dir", default=DEFAULT_REPO_DIR)
    start.add_argument("--host", default="127.0.0.1")
    start.add_argument("--port", type=int, default=3100)
    start.add_argument("--log-file", default=DEFAULT_LOG_FILE)
    start.add_argument("--timeout", type=int, default=60)
    start.add_argument("--foreground", action="store_true")
    start.add_argument("--debug-mp-request", action="store_true")
    start.set_defaults(func=cmd_start_service)

    check = subparsers.add_parser("check-login", help="validate auth-key and show login account")
    check.add_argument("--base-url", default=DEFAULT_BASE_URL)
    check.add_argument("--auth-key", required=True)
    check.set_defaults(func=cmd_check_login)

    search = subparsers.add_parser("search-account", help="search mp accounts")
    search.add_argument("--base-url", default=DEFAULT_BASE_URL)
    search.add_argument("--auth-key", required=True)
    search.add_argument("--keyword", required=True)
    search.add_argument("--begin", type=int, default=0)
    search.add_argument("--size", type=int, default=5)
    search.set_defaults(func=cmd_search_account)

    articles = subparsers.add_parser("list-articles", help="list articles for one fakeid")
    articles.add_argument("--base-url", default=DEFAULT_BASE_URL)
    articles.add_argument("--auth-key", required=True)
    articles.add_argument("--fakeid", required=True)
    articles.add_argument("--keyword", default="")
    articles.add_argument("--begin", type=int, default=0)
    articles.add_argument("--size", type=int, default=5)
    articles.set_defaults(func=cmd_list_articles)

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
