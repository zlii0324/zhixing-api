# 知行智能陪练 · API

FastAPI、SQLAlchemy、MySQL 8 和独立任务进程。提供员工与工序管理、Wiki 陪学、AI 陪练、六维评分和培训分析。员工数据、知识库、模型、IAM 和网关由部署方提供。

## 部署

使用 Docker Compose 和已创建的空 MySQL 8 数据库，字符集 utf8mb4，支持窗口函数。应用容器必须能访问数据库。已有业务库升级前先备份，并在副本上验证迁移。

```sh
git clone https://github.com/zlii0324/zhixing-api.git
git clone https://github.com/zlii0324/zhixing-student.git
git clone https://github.com/zlii0324/zhixing-admin.git
cd zhixing-api
cp .env.example .env
chmod 600 .env
```

在 `.env` 中填写 `DB__HOST`、`DB__PORT`、`DB__USER`、`DB__PASSWORD`、`DB__DATABASE`。使用容器能访问的数据库主机名。完整配置见 [.env.example](.env.example)。不要将密码、授权码或员工信息提交到仓库。

```sh
docker compose build api
docker compose run --rm api python -m alembic upgrade head
docker compose run --rm api python -m app.bootstrap
docker compose -f compose.yaml -f compose.web.yaml up -d --build
curl -fsS http://127.0.0.1:8001/health/ready
```

新库初始化会创建基础配置、通识入口、部门授权和首个管理账号。默认用户名为 `admin`，按提示设置密码。自动化部署可通过一次性环境变量 `BOOTSTRAP_ADMIN_USERNAME` 和 `BOOTSTRAP_ADMIN_PASSWORD` 配合 `docker compose run --rm -T -e BOOTSTRAP_ADMIN_USERNAME -e BOOTSTRAP_ADMIN_PASSWORD api python -m app.bootstrap` 执行。已有账号时跳过初始化。已有业务库请沿用原账号、课程和权限配置。

只部署后端时省略两个前端仓库，将启动命令换成 `docker compose up -d --build api worker`。默认仅监听宿主机回环地址。管理端位于 [管理中心](http://127.0.0.1:5174/admin/)，学员端位于 [学习首页](http://127.0.0.1:5173/student/)。对外提供服务时由 HTTPS 网关代理，流式对话接口需关闭缓冲。

## 接入顺序

1. **员工**。现有消息消费者将员工写入 `tran_employee_sso`。运行 `docker compose run --rm sso-sync` 同步到 `t_employee`。如需手工管理，设 `EMPLOYEE_SOURCE=local` 并通过管理端录入。为学员分配小工序后才显示学习地图。
2. **Wiki**。填写 `WEKNORA_BASE_URL`、`WEKNORA_API_KEY`、`WEKNORA_KB_IDS`，执行 `docker compose run --rm wiki-sync`。同步只更新已发布的页面。首次部署需根据课程目录为 `t_learning_unit` 配置模块、标题、唯一 slug、类型 WIKI、对应的 `wiki_kb_id` 和 `wiki_slug`，通识章节还需填写关联的 `dim_id`。已有单元可用 `docker compose run --rm api python -m scripts.bind_wiki --unit-id ID --kb-id KB --slug SLUG` 重新绑定。同步间隔为零时执行一次。设置正数秒后可运行 `docker compose --profile sso --profile wiki up -d sso-sync wiki-sync` 定时同步。
3. **身份认证**。管理端使用账号密码。学员端要求企业 IAM 的受信任服务端适配器。适配器校验身份后，在后端事务中调用 `await AuthService(db).issue_iam_code(emp_id, "STUDENT")`，提交后将学员引导至 `/student/#code=<一次性授权码>`。授权码有效期 60 秒，仅限本人对应的登录端使用。仓库不包含企业 IAM 客户端或公开发码接口，不接受浏览器直接指定工号登录。
4. **AI**。填写 `LLM__BASE_URL`、`LLM__MODEL`、`LLM__API_KEY` 以使用内部 OpenAI 兼容服务。按需为模型和 WeKnora 配置允许访问的内部主机名。独立练习接口通过 `LOCAL_PRACTICE=1` 开启。
5. **知识大脑**。配置 `KHM_BASE`、`AICHAT_APP_ID` 和 `GENERAL_AICHAT_APP_ID`。设置以 `/training-api` 结尾的 HTTPS 地址 `TRAINING_AGENT_BASE_URL`。为 `TRAINING_AGENT_KEY` 与 `TRAINING_REPORT_SECRET` 分别生成独立的随机密钥，前者至少 24 个可打印 ASCII 字符，后者至少 32 字节。网关只向已认证的 Agent 放行 `/training-api/api/internal/` 并传递 `X-Training-Agent-Key`。报告浏览入口为 `/training-api/embed/report/`，避免在日志记录令牌。配置变更后重新创建相关容器。
