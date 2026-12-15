---
name: portrait-cutout-api
description: 人像发丝级透明底抠图（支持单张与文件夹批量处理），通过远程接口直接出图，无需本地模型或额外依赖。用户说“抠图”“帮我抠个图”“去背景”“透明底”“人像抠图”“发丝抠图”“批量抠图”“证件照换底”时优先调用本技能。
---

# 人像抠图（远程接口 / 批量版）

通过 OpenAI 兼容的 `/v1/images/edits` 接口（接入 `new-api`）完成高精度人像发丝抠图，输出透明背景 PNG。**本 Skill 不包含任何本地模型，也不依赖 PyTorch/OpenCV/Pillow，仅需 Python 3 标准库**，适合在客户端 Codex 直接使用。

把 `SCRIPT` 设成本 Skill 目录下 `scripts/cutout_batch.py` 的绝对路径。

## 1. 配置接口与密钥（配一次永久生效）

如果客户本来就在用 `https://modelflux.cn` 跑 Codex（已配好 `OPENAI_API_KEY` 或 `~/.codex/auth.json` + `~/.codex/config.toml`），**无需重复配置，直接调用即可**。

如果要单独指定抠图专用 Key，运行一次 `--save-config` 存到用户目录下的 `~/.portrait-cutout-api.json`（权限 `600`，不放进 Skill 或项目目录）：

```bash
python3 "$SCRIPT" --save-config \
  --base-url "https://modelflux.cn/v1" \
  --api-key "sk-你的new-api令牌" \
  --model portrait-cutout-fast
```

读取优先级：命令行参数 > `PORTRAIT_CUTOUT_API_*` 环境变量 > `~/.portrait-cutout-api.json` > `OPENAI_*` 环境变量 > `~/.codex/{auth.json,config.toml}`。

## 2. 单张与批量抠图

```bash
# 单张抠图（输出同目录 photo_cutout.png）
python3 "$SCRIPT" photo.jpg

# 批量处理整个文件夹（支持并发与跳过已生成文件）
python3 "$SCRIPT" ./photos --out-dir ./cutouts --concurrency 2 --skip-existing

# 递归处理子目录并保留目录结构 + 导出执行报告
python3 "$SCRIPT" ./photos -r --out-dir ./cutouts --concurrency 2 --json-report ./cutouts/report.json
```

## 3. 常用参数

| 参数 | 说明 | 默认值 |
|---|---|---|
| `--model` | `portrait-cutout-fast`（1024+全分辨率 ViTMatte，约 23 秒，推荐）或 `portrait-cutout-hq`（2048 极致精度，约 78 秒） | `portrait-cutout-fast` |
| `--out-dir` | 批量输出根目录；不传则输出到原图同目录 | 原图同目录 |
| `--suffix` | 输出文件名后缀（`.png` 前） | `_cutout` |
| `--bg` | 可选纯色底（如 `blue`、`white`、`red`、`#3c78dc`）；留空输出透明背景 | 空（透明底） |
| `--concurrency` | 批量并发数（建议 2–4，避免打满服务端队列） | `2` |
| `--skip-existing` | 已存在目标文件时跳过，方便断点续跑 | 关闭 |
| `--overwrite` | 允许覆盖已存在的输出文件 | 关闭 |
| `--timeout` | 单张超时秒数 | `180` |

## 4. 欠费充值与交付核对

- **余额不足 / 欠费**：若接口返回余额不足、额度用尽或欠费报错，直接提示用户前往 `https://modelflux.cn` 登录充值；充值完成后可加 `--skip-existing` 续跑，已抠好的图片不会重复扣费。
- **结果核对**：命令结束会打印 `Summary: total=... ok=... skipped=... failed=...`。核对失败数为 0、输出 `.png` 文件存在且非空；如有失败条目，先检查余额、模型权限或网络，再加 `--skip-existing` 重跑补齐。
