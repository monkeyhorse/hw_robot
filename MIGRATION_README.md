# 迁移与恢复说明

## 迁移包内容

迁移ZIP包含项目源代码、配置、合成数据、文档、研究材料、运行报告和本交接文件；仅排除虚拟环境、缓存、版本控制内部文件及常见凭据文件。

逐字聊天历史不属于项目目录，本包使用`docs/HANDOFF.md`恢复工作上下文，不等同于目标GPT中的原生对话导入。

## 新设备恢复

1. 将ZIP复制到移动硬盘或私有云盘并传到新设备；
2. 解压到新的工作目录，路径可以与原设备不同；
3. 安装Python 3.10+，在项目根目录执行`python -m pip install -r requirements.txt`；
4. 执行`python scripts/run_all_checks.py`，确认全部通过；
5. 在新GPT中上传项目或至少提供`AGENTS.md`、`docs/HANDOFF.md`和`README.md`；
6. 使用`docs/HANDOFF.md`末尾的首条指令继续。

## 安全

不要迁移`auth.json`、账号Cookie、API Key、`.env`或其他凭据。新设备应独立登录GPT/Codex账号。
