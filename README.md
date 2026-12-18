<div align="center">

# ✂️ portrait-cutout-api

**一句话发丝级透明底抠图 · 零依赖批量 Agent Skill**  
*Hair-level transparent portrait cutout Skill for Codex, Claude Code & OpenAI-compatible AI Agents*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20only)-brightgreen)](#为什么选择-portrait-cutout-api)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-Codex%20%7C%20Claude%20Code%20%7C%20Antigravity-7c3aed)](./SKILL.md)
[![Model Flux](https://img.shields.io/badge/Skill%20Center-modelflux.cn-0ea5e9)](https://modelflux.cn/skills)
[![GitHub stars](https://img.shields.io/github/stars/pangxin12345/portrait-cutout-api?style=social)](https://github.com/pangxin12345/portrait-cutout-api)

[效果演示](#-实测效果演示) · [快速安装](#-快速安装) · [30 秒上手](#-30-秒上手) · [模型档位与价格](#-模型档位与价格) · [规格与边界](#-支持的环境与规格) · [常见问题](#-常见问题) · [官方文档](https://modelflux.cn/docs/skills/)

</div>

> **portrait-cutout-api 是什么？**  
> `portrait-cutout-api` 是由 [Model Flux](https://modelflux.cn/skills) 开源（MIT 协议）的零依赖人像发丝级透明底抠图 Agent Skill，适用于 Codex、Claude Code、Antigravity 及任意支持 Python 3.11+ 命令行的 AI Agent。它仅依赖 Python 标准库，通过 OpenAI 兼容接口 `POST /v1/images/edits` 完成单张或整目录批量抠图与证件照换底（按实际输出张数计费，¥0.05/张起，服务端不留存原图），完整安装与使用指南见 [Model Flux 官方 Skill 中心](https://modelflux.cn/skills) 与 [Skill 使用文档](https://modelflux.cn/docs/skills/)。

---

## ✨ 实测效果演示

> 非生图重绘，**100% 保留原图五官、肤质与服装细节**；哪怕是**白墙前的浅色毛衣**和**逆光细碎飞发**，换上深底/蓝底也干净无白边。

<p align="center">
  <img src="./assets/demo-showcase.jpg" alt="Hair-level portrait cutout before and after showcase" width="100%" />
</p>

<p align="center">
  <sub>从左到右：原图（含复杂飞发与浅色毛衣） / 透明背景 PNG（棋盘格预览） / 证件蓝底预览 / 发丝与毛衣边缘局部放大</sub>
</p>

---

## 🚀 为什么选择 portrait-cutout-api？

| 痛点 | 传统本地抠图 Skill | `portrait-cutout-api` |
|---|---|---|
| **安装体积** | 动辄 2–5 GB（PyTorch + 模型权重） | **< 30 KB，纯 Python 标准库，零依赖** |
| **电脑配置** | 没显卡跑得慢、动辄吃光内存 / 报沙箱错 | **任何轻薄本秒跑**（Mac / Windows / Linux） |
| **画质保真** | 普通生图容易改脸、画假透明格子 | **真 RGBA 透明通道，像素级保留原图细节** |
| **批量能力** | 通常只能单张处理 | **支持多图 / 整文件夹 / 递归子目录 / 并发 / 断点续跑** |
| **使用方式** | 记一堆参数和脚本 | **直接拖图进 Codex 说“帮我抠图”就行** |

### 核心特性

- 🪶 **零本地模型、零第三方依赖**：不需要 `pip install` 任何包，Mac / Windows / Linux 只要有 Python 3 就能直接跑。
- ✂️ **发丝级透明底 + 边缘去白边**：专为细碎碎发、白衣贴白墙等高难场景打磨，直接输出标准 RGBA PNG，也支持一键换纯色底（白/蓝/红/任意十六进制色值）。
- 📂 **就地输出，拖哪放哪**：从桌面或文件夹拖入的照片，默认直接把 `<原文件名>_cutout.png` 生成在**原照片同一个目录**下，不乱建临时目录。
- ⚡ **整目录批量处理 + 断点续跑**：支持并发控制、保留子目录结构、跳过已生成文件（`--skip-existing`，中断重跑不重复扣费）、原子写入防坏图、可选导出 JSON 报告。
- 🔐 **安全与隐私优先**：Skill 包内**不含任何 API Key**；严格绑定 `base_url` 与对应 Key（绝不把你的官方 OpenAI Key 发往第三方）；自动检测剪贴板异常控制字符（兼容 Windows CMD 粘贴）；服务端不留存客户原图。
- 🔄 **友好的异常引导**：
  - 首次缺 Key 或 Key 过期/无效 → 退出码 `3`（`AUTH_REQUIRED`），自动提示输入并保存到本机 `~/.portrait-cutout-api.json`（权限 `600`）后重试；
  - 账户余额不足 / 欠费 → 退出码 `4`（`QUOTA_REQUIRED`），立即停止无效重试并引导前往 [modelflux.cn](https://modelflux.cn) 充值。

---

## 📦 快速安装

### 方式一：直接克隆到技能目录（推荐）

```bash
git clone https://github.com/pangxin12345/portrait-cutout-api.git ~/.codex/skills/portrait-cutout-api
```

### 方式二：下载 Release 压缩包

前往 [GitHub Releases](https://github.com/pangxin12345/portrait-cutout-api/releases) 下载最新版本压缩包，解压到 `~/.codex/skills/portrait-cutout-api`（或对应 Agent 的技能目录）。

> 仅需 `SKILL.md` 和 `scripts/cutout_batch.py` 两个文件即可运行，可安全打包分发给团队成员，不含任何密钥。

---

## ⚡ 30 秒上手

### 1. 配置 API Key（配一次永久生效）

前往 [https://modelflux.cn](https://modelflux.cn) 注册并创建 API 令牌，执行一次保存（权限自动设为 `600`，存在用户目录，不会进入 Skill 或项目仓库）：

```bash
python3 ~/.codex/skills/portrait-cutout-api/scripts/cutout_batch.py --save-config \
  --base-url "https://modelflux.cn/v1" \
  --api-key "sk-你的令牌"
```

> 💡 **如果你本来就在用 `modelflux.cn` 跑 Codex**：脚本会自动复用你本机已配好的 Codex 网关与令牌，**零配置直接可用**！

### 2. 在 Codex 里直接对话使用

直接把照片（单张、多张或整个文件夹）拖进 Codex，说一句：

- “帮我抠图”
- “把这两张照片去掉背景，做成透明底 PNG”
- “把这个文件夹里的人像批量抠图，换成证件蓝底”
- “这张图要求最高精度，用 hq 重抠一下”

### 3. 或直接命令行调用

```bash
SCRIPT=~/.codex/skills/portrait-cutout-api/scripts/cutout_batch.py

# 单张或多张（默认就地输出 xxx_cutout.png 到原图目录）
python3 "$SCRIPT" --no-prompt photo1.jpg photo2.jpg

# 整目录批量抠图（默认 portrait-cutout-fast，2 并发，已存在自动跳过）
python3 "$SCRIPT" --no-prompt ./photos --concurrency 2 --skip-existing

# 递归处理子目录 + 集中导出 + 生成 JSON 报告
python3 "$SCRIPT" --no-prompt ./photos -r \
  --out-dir ./cutouts --concurrency 2 --skip-existing --json-report ./cutouts/report.json

# 一键换纯色底（支持 white / blue / red / black 或任意 #rrggbb）
python3 "$SCRIPT" --no-prompt photo.jpg --bg "#3c78dc"
```

---

## 📊 模型档位与价格

按实际输出张数计费（不按 token 计费），可在 [modelflux.cn](https://modelflux.cn) 随时按需充值：

| 模型 ID | 分辨率 | 定位 | 单价（按张） | 适用场景 |
|---|---|---|---|---|
| `portrait-cutout-lite` | 1024 标准 | 极速普通抠图（极速出图） | **¥0.05 / 张** | 人像 / 商品 / 宠物通用、大批量快速去背景 |
| `portrait-cutout-fast` ⭐ | 1024 精修 | **标准发丝精修（默认）** | **¥0.15 / 张** | 证件照、日常人像、细碎发丝、浅色衣服贴浅墙 |
| `portrait-cutout-hq` | 2048 超清 | 超清发丝精修 | **¥0.45 / 张** | 3000px+ 高清大图、对细节要求极致的精修人像 |

> 选档策略：Skill 默认优先使用 **`portrait-cutout-fast`**；如果你对某张图的边缘想更进一步，只需补一句“用 `portrait-cutout-hq` 重抠”即可。

---

## 🛠️ 支持的环境与规格

| 项目 | 规格说明 |
|---|---|
| **支持系统** | macOS / Windows / Linux |
| **运行环境** | Python 3.11+（仅使用标准库，零第三方依赖，无需 `pip install`） |
| **兼容客户端** | Codex、Claude Code、Antigravity 及任意支持执行 Python CLI 的 Agent / 终端 |
| **支持输入格式** | `.jpg`、`.jpeg`、`.png`、`.webp`、`.bmp`、`.tif`、`.tiff`（支持单文件与递归目录） |
| **输出格式** | 标准 RGBA 透明背景 `.png`，或通过 `--bg` 指定纯色底（默认后缀 `_cutout.png`，就地输出到原图目录） |
| **接口协议** | OpenAI 兼容接口 `POST /v1/images/edits`（默认 `https://modelflux.cn/v1`） |
| **默认并发 / 超时** | `--concurrency 2` / `--timeout 300` 秒 / `--retries 0`（已送达请求绝不重复发送，防重复扣费） |
| **本机配置位置** | `~/.portrait-cutout-api.json`（自动设为权限 `600`，不写入仓库） |
| **当前版本 / 协议** | `v1.0.0`（2026-12-18） / MIT License |

### 适用边界（什么时候不适合用它）

- **需要完全离线运行**：本 Skill 通过远程接口处理图片，必须联网并配置可用的 `modelflux.cn` API Key。
- **视频逐帧抠图**：仅支持静态图片单张或目录批量处理，不提供视频流/序列帧跟踪抠图。
- **HEIC / RAW 等格式**：需先转换为 JPG、PNG 或 WebP 后再传入。

---

## ❓ 常见问题

**Q：支持哪些 AI 客户端？**  
A：原生适配 **Codex**、**Claude Code** 和 **Antigravity**，也支持直接作为独立 Python CLI 在任意终端、自动化脚本或其他 Agent 中调用。官方下载页见 [modelflux.cn/skills](https://modelflux.cn/skills)。

**Q：会自动把我的官方 OpenAI Key 发给第三方吗？**  
A：不会。脚本自动复用 Codex 配置时，严格按 `base_url` 与 Key 成对校验，只接受指向 `modelflux.cn`（或显式配置地址）的那一对；你的官方 OpenAI Key 永远不会被发送到 `modelflux.cn`。

**Q：会不会泄露我的照片或 API Key？**  
A：不会。Skill 源码完全开源透明、不含任何 Key；你的 Key 只保存在你自己的 `~/.portrait-cutout-api.json`（权限 `600`）中；图片只发送到你配置的 `base_url` 接口，服务端仅记录请求耗时/尺寸等统计元数据，**不保存原始图片**。

**Q：批量跑 100 张中途断网或余额不足怎么办？**  
A：先到 [modelflux.cn](https://modelflux.cn) 充值（如余额不足），然后重新执行命令并加上 `--skip-existing`，已经抠好的图片会自动跳过，**不会重复扣费**。

**Q：Windows 终端输入 Key 报错怎么办？**  
A：在 Windows CMD 隐藏输入下请勿按 `Ctrl+V`（会写入不可见控制字符），请改用鼠标右键粘贴，或直接执行 `--save-config --api-key "sk-..."`。

---

## 🌐 English Summary

**portrait-cutout-api** is an open-source (MIT), zero-dependency Python 3.11+ Agent Skill by [Model Flux](https://modelflux.cn/skills) for hair-level transparent portrait cutout and ID photo background replacement. It runs on macOS, Windows, and Linux without `pip install` or local GPU/model downloads, supports single images and recursive batch folders (`.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, `.tiff`) with resumable `--skip-existing`, outputs RGBA PNGs alongside source files, and calls the OpenAI-compatible `POST /v1/images/edits` endpoint with per-image pricing (`portrait-cutout-lite` ¥0.05/image, `portrait-cutout-fast` ¥0.15/image default, `portrait-cutout-hq` ¥0.45/image). Source images are not retained on the server, and API keys stay strictly on the user's machine (`~/.portrait-cutout-api.json`, mode `600`). See the [Official Skill Center](https://modelflux.cn/skills) and [Documentation](https://modelflux.cn/docs/skills/).

---

## 🧪 本地运行单元测试

```bash
python3 -m unittest discover -s tests -v
```

## 📄 开源协议

本项目基于 [MIT License](./LICENSE) 完全开源，欢迎 Star、Fork 与 PR！
