# voicebot

Voicebot 项目，当前阶段先建立 Python 项目骨架。

```text
voicebot/
├── app/             # UI、API、CLI 和程序入口
├── component/       # 按业务能力组织的应用逻辑
├── config/          # 集中配置与配置读取
├── util/            # SDK、音频设备、协议和外部系统的底层封装
├── .env             # 本地环境配置，不提交 Git
├── .env.example     # 环境配置模板，随代码提交
├── .python-version  # 本地开发使用的 Python 版本
├── pyproject.toml   # 项目元数据与依赖声明
└── uv.lock          # uv 生成的依赖锁文件
```

依赖方向：`app → component → util`。入口保持轻量，业务流程放在
`component/`，部署相关配置统一放在 `.env`，由 `config/` 读取。

新环境可执行 `cp .env.example .env` 创建本地配置文件。

使用 `uv` 管理 Python 环境和依赖，开发版本为 Python 3.10：

```bash
uv sync --locked          # 根据锁文件创建或同步 .venv
uv add <package>          # 添加运行依赖并更新锁文件
uv add --dev <package>    # 添加开发依赖
uv remove <package>       # 删除依赖
uv run python --version  # 在项目环境内执行命令
```

`pyproject.toml`、`uv.lock` 和 `.python-version` 随代码提交，`.venv/`
由本地生成并已被 Git 忽略。

BytePlus ASR 最小示例位于 `util/asr_helper/byteplus_asr.py`，通过
[官方 WebSocket 接口](https://docs.byteplus.com/en/docs/byteplusvoice/asrstreaming)
将本地 WAV 文件转成文字。音频须为 16 kHz、单声道、16 位 PCM。

在 `.env` 中填写 `BYTEPLUS_API_KEY`（BytePlus Seed Speech 控制台 API Key），
服务地址和资源 ID 已写在 `util/asr_helper/byteplus_asr.py` 中。

```bash
uv sync --locked
uv run python -m util.asr_helper.byteplus_asr
```

命令转写项目中的 `data/audio/audio_test.wav` 并输出最终文本。`BytePlusASR` 使用 `python-dotenv` 自动加载项目根目录的
`.env`，已有环境变量优先。调用 `transcribe_file()` 前需要先调用 `connect()`，结束后用 `close()` 释放连接。
同一客户端的转写任务串行执行。

```python
from util.asr_helper.byteplus_asr import BytePlusASR

client = BytePlusASR()
await client.connect()
try:
    text = await client.transcribe_file("audio.wav")
finally:
    await client.close()
```

连接断开后需再次调用 `connect()`。服务端是否允许在同一连接上连续转写多个文件尚未实测。
转写中断时不会自动重发音频。目前仅支持文件输入，尚未接入麦克风。
