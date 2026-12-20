"""Pull generated Wiki pages from the configured self-hosted WeKnora instance."""
import asyncio
from dataclasses import dataclass, field
import logging
import os
import re

import httpx

from app.core import Fault
from app.db import connect
from app.internal_url import internal_base_url
from app.services.wiki_sync import KB_ID, sync_wiki


log = logging.getLogger("weknora")


@dataclass(frozen=True)
class Config:
    base_url: str
    api_key: str = field(repr=False)
    kb_ids: tuple[str, ...]
    interval: int

    @classmethod
    def load(cls, env):
        url = internal_base_url(env.get("WEKNORA_BASE_URL", ""))
        key = env.get("WEKNORA_API_KEY", "").strip()
        ids = tuple(dict.fromkeys(s.strip() for s in env.get("WEKNORA_KB_IDS", "").split(",")))
        interval = env.get("WEKNORA_SYNC_INTERVAL_SECONDS", "0").strip()
        if httpx.URL(url).raw_path != b"/":
            raise ValueError("WEKNORA_BASE_URL 需要本地 WeKnora 的 HTTP(S) 根地址")
        if not re.fullmatch(r"[!-~]+", key):
            raise ValueError("WEKNORA_API_KEY 未配置或格式无效")
        if not all(KB_ID.fullmatch(k) for k in ids):
            raise ValueError("WEKNORA_KB_IDS 需要逗号分隔的知识库 ID")
        if not re.fullmatch(r"[0-9]{1,9}", interval):
            raise ValueError("WEKNORA_SYNC_INTERVAL_SECONDS 需要非负整数秒")
        return cls(url, key, ids, int(interval))

    def client(self, *, transport=None):
        return httpx.AsyncClient(base_url=self.base_url, headers={"X-API-Key": self.api_key},
                                 trust_env=False, follow_redirects=False, transport=transport,
                                 timeout=httpx.Timeout(30.0, connect=5.0))


async def run(client, config):
    while True:
        ok = True
        for i, kb_id in enumerate(config.kb_ids, 1):
            try:
                result = await sync_wiki(client, kb_id)
                log.info("Wiki 库 %d 共 %d 页，写入 %d 页，停用 %d 页",
                         i, result["received"], result["updated"], result["retired"])
            except Exception as exc:
                ok = False
                # Third-party exception strings may contain request URLs, SQL, or page contents.
                log.error("Wiki 库 %d 同步失败，错误码 %s", i, exc.code if isinstance(exc, Fault) else type(exc).__name__)
        if config.interval == 0:
            return 0 if ok else 1
        await asyncio.sleep(config.interval)


async def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        config = Config.load(os.environ)
    except ValueError as exc:
        log.error("%s", exc)
        return 2
    engine = connect()
    try:
        async with config.client() as client:
            return await run(client, config)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
