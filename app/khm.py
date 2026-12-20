"""KHM chat links use only public routing information. Agent credentials stay server-side."""
import os
import re
from urllib.parse import urlsplit

from app.core import Fault


def _ids():
    process = os.getenv("AICHAT_APP_ID", "").strip()
    legacy = os.getenv("TRAINING_AGENT_APP_ID", "").strip()
    general = os.getenv("GENERAL_AICHAT_APP_ID", "").strip()
    if process and legacy and process != legacy:
        raise Fault(503, "INVALID_KHM_CONFIG", "工序陪练应用 ID 配置冲突")
    process = process or legacy
    if (process and process == general) or any(
        value and not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", value) for value in (process, general)
    ):
        raise Fault(503, "INVALID_KHM_CONFIG", "请核对工序和通识陪练应用 ID")
    return process, general


def process_app_id() -> str:
    return _ids()[0]


def general_app_id() -> str:
    return _ids()[1]


def public_config():
    base = os.getenv("KHM_BASE", "").strip().rstrip("/")
    if not base:
        return None
    # An invalid optional integration must not prevent access to learning or reports.
    try:
        url = urlsplit(base)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                or url.port == 0 or not base.isascii() or not base.isprintable()
                or re.search(r"[\s\\?#]", base) or url.netloc.endswith(":")
                or not re.fullmatch(r"[A-Za-z0-9_.\-\[\]:]+", url.netloc)):
            return None
        process, general = _ids()
    except (ValueError, Fault):
        return None
    if not process and not general:
        return None
    return {"base_url": base, "process_app_id": process, "general_app_id": general}
