from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


class WechatApiError(RuntimeError):
    pass


@dataclass
class WechatClient:
    base_url: str
    auth_key: str
    timeout: int = 30
    page_delay_seconds: float = 1.0
    retry_attempts: int = 4
    retry_backoff_seconds: float = 3.0

    def _request_json(self, path: str, query: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = self.base_url.rstrip("/") + path
        if query:
            url = f"{url}?{urllib.parse.urlencode(query)}"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "X-Auth-Key": self.auth_key,
            },
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def check_login(self) -> Dict[str, Any]:
        return self._request_json("/api/web/mp/info")

    def search_account(self, keyword: str, begin: int = 0, size: int = 5) -> Dict[str, Any]:
        data = self._request_json(
            "/api/public/v1/account",
            {"keyword": keyword, "begin": begin, "size": size},
        )
        self._ensure_success(data)
        return data

    def list_articles(
        self, fakeid: str, begin: int = 0, size: int = 10, keyword: str = ""
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = {"fakeid": fakeid, "begin": begin, "size": size}
        if keyword:
            query["keyword"] = keyword
        last_error: Optional[WechatApiError] = None
        for attempt in range(self.retry_attempts + 1):
            data = self._request_json("/api/public/v1/article", query)
            try:
                self._ensure_success(data)
                return data
            except WechatApiError as exc:
                last_error = exc
                if "freq control" not in str(exc).lower() or attempt >= self.retry_attempts:
                    raise
                time.sleep(self.retry_backoff_seconds * (attempt + 1))

        if last_error:
            raise last_error
        raise WechatApiError("wechat api failed")

    def fetch_all_articles(self, fakeid: str, page_size: int = 10) -> List[Dict[str, Any]]:
        begin = 0
        articles: List[Dict[str, Any]] = []
        while True:
            data = self.list_articles(fakeid=fakeid, begin=begin, size=page_size)
            batch = data.get("articles") or []
            if not batch:
                break
            articles.extend(batch)
            if len(batch) < page_size:
                break
            begin += page_size
            time.sleep(self.page_delay_seconds)
        return articles

    @staticmethod
    def _ensure_success(data: Dict[str, Any]) -> None:
        base_resp = data.get("base_resp") or {}
        if base_resp.get("ret") not in (0, None):
            raise WechatApiError(base_resp.get("err_msg") or "wechat api failed")
