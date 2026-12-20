"""Validate service credentials and issue short-lived, single-report links."""
from dataclasses import dataclass, field
import hmac
import os
import re
import time
from urllib.parse import urlsplit

from app.core import Fault
from app.khm import general_app_id, process_app_id


REPORT_TTL = int(os.getenv("TRAINING_REPORT_TTL_SECONDS", "1800"))
if REPORT_TTL <= 0:
    raise ValueError("TRAINING_REPORT_TTL_SECONDS 需要正整数秒")


def agent_base_url():
    base = os.getenv("TRAINING_AGENT_BASE_URL", "").strip().rstrip("/")
    try:
        url = urlsplit(base)
        local = url.hostname in ("127.0.0.1", "localhost", "::1")
        if (not url.hostname or url.username is not None or "?" in base or "#" in base
                or not re.fullmatch(r"[A-Za-z0-9_.\-\[\]:]+", url.netloc) or url.netloc.endswith(":")
                or url.path != "/training-api" or not base.isascii() or not base.isprintable()
                or " " in base or "\\" in base or url.port == 0
                or not (url.scheme == "https" or (local and url.scheme == "http"))):
            raise ValueError
    except ValueError as exc:
        raise Fault(503, "INVALID_AGENT_URL", "请配置陪练报告访问地址") from exc
    return base


@dataclass(frozen=True)
class AgentAccess:
    key: bytes = field(repr=False)
    signing_key: bytes = field(repr=False)
    base: str
    app_id: str
    general_id: str

    def application(self, kind):
        app_id = self.general_id if kind == "UNIT" else self.app_id
        if not app_id:
            raise Fault(503, "AGENT_DISABLED", "当前陪练类型尚未配置知识大脑应用")
        return app_id

    @classmethod
    def load(cls):
        raw = os.getenv("TRAINING_AGENT_KEY", "")
        if raw and (len(raw) < 24 or not raw.isascii() or not raw.isprintable() or raw.strip() != raw):
            raise Fault(503, "INVALID_AGENT_KEY", "外部陪练服务密钥配置错误")
        if not raw:
            raise Fault(503, "AGENT_DISABLED", "外部陪练服务尚未配置")
        base = agent_base_url()
        secret = os.getenv("TRAINING_REPORT_SECRET", "").encode()
        if len(secret) < 32 or secret == raw.encode():
            raise Fault(503, "INVALID_REPORT_KEY", "请配置独立的报告签名密钥，至少 32 字节")
        return cls(raw.encode(), secret,
                   base, process_app_id(), general_app_id())

    def authenticate(self, header):
        if not header or not hmac.compare_digest(self.key, header.encode()):
            raise Fault(401, "AGENT_AUTH_REQUIRED", "未通过陪练服务身份校验")

    def _sign(self, payload):
        return hmac.digest(self.signing_key, ("agent-report:v1:" + payload).encode(), "sha256").hex()

    def link(self, session, expires):
        payload = f"{session.id}.{session.version}.{expires}"
        token = f"{payload}.{self._sign(payload)}"
        return {"report_token": token, "report_url": f"{self.base}/embed/report/{token}"}

    def verify(self, token):
        try:
            payload, signature = token.rsplit(".", 1)
            if not signature.isascii() or not hmac.compare_digest(self._sign(payload), signature):
                raise ValueError
            sid, version, expires = payload.split(".")
            if int(expires) <= time.time():
                raise ValueError
            return sid, int(version)
        except ValueError as exc:
            raise Fault(403, "INVALID_REPORT", "报告链接失效，请重新获取") from exc
