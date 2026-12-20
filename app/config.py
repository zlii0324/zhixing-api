"""Deployment inputs. Never interpolate a raw password into a connection string."""
from sqlalchemy import URL, make_url


def database_url(env):
    keys = ["DB__HOST", "DB__USER", "DB__PASSWORD", "DB__DATABASE"]
    direct = env.get("DATABASE_URL")
    if any(k in env for k in [*keys, "DB__PORT"]):
        if any(k not in env for k in keys):
            raise ValueError("DB__HOST / DB__USER / DB__PASSWORD / DB__DATABASE 需要一起提供")
        port = int(env.get("DB__PORT", "3306"))
        if not 0 < port <= 65535:
            raise ValueError("DB__PORT 超出范围")
        url = URL.create("mysql+asyncmy", host=env["DB__HOST"], port=port, username=env["DB__USER"],
                         password=env["DB__PASSWORD"], database=env["DB__DATABASE"], query={"charset":"utf8mb4"})
        if direct:
            other = make_url(direct)
            if other.set(port=other.port or 3306).update_query_dict({"charset":"utf8mb4"}) != url or (
                    other.query.get("charset","utf8mb4") != "utf8mb4"):
                raise ValueError("DATABASE_URL 与 DB__ 分项不一致")
        return url
    if direct:
        return make_url(direct)
    raise ValueError("缺少 DATABASE_URL 或 DB__ 配置")
