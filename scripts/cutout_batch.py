#!/usr/bin/env python3
"""Batch portrait cutout client calling an OpenAI-compatible /v1/images/edits API (zero third-party deps)."""

import argparse
import base64
import concurrent.futures
import getpass
import ipaddress
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.client import IncompleteRead
from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
DEFAULT_CONFIG_PATH = Path.home() / ".portrait-cutout-api.json"
DEFAULT_BASE_URL = "https://modelflux.cn/v1"
TOPUP_URL = "https://modelflux.cn"
EXIT_AUTH_ERROR = 3
EXIT_QUOTA_ERROR = 4
INVALID_KEY_MESSAGE = "API Key 格式无效，请复制不含空白或控制字符的完整 Key。"

QUOTA_ERR_KEYWORDS = (
    "insufficient_user_quota",
    "insufficient_quota",
    "quota is not enough",
    "exceeded your current quota",
    "balance",
    "额度不足",
    "余额不足",
    "欠费",
)

AUTH_ERR_KEYWORDS = (
    "invalid_api_key",
    "invalid api key",
    "invalid token",
    "expired",
    "unauthorized",
    "authentication",
    "token is disabled",
    "token has expired",
    "key is invalid",
    "无效的令牌",
    "令牌已过期",
    "令牌已被禁用",
    "令牌不存在",
    "过期",
    "无效",
    "未提供令牌",
)


class AuthError(RuntimeError):
    """Raised when the API key is missing, invalid, expired, or disabled."""


class QuotaError(RuntimeError):
    """Raised when the account balance or quota is insufficient."""


def is_quota_error(http_code: int, body: str) -> bool:
    if http_code == 402:
        return True
    low = (body or "").lower()
    return any(k in low for k in QUOTA_ERR_KEYWORDS)


def is_auth_error(http_code: int, body: str) -> bool:
    if is_quota_error(http_code, body):
        return False
    if http_code == 401:
        return True
    if http_code == 403:
        low = (body or "").lower()
        return any(k in low for k in AUTH_ERR_KEYWORDS)
    return False


def api_key_is_valid(value: str) -> bool:
    return isinstance(value, str) and bool(value) and all("!" <= char <= "~" for char in value)


def describe_invalid_key(value: str) -> str:
    if not isinstance(value, str) or not value:
        return "未检测到可用的 API Key。"
    reasons = []
    if "\x16" in value:
        reasons.append("检测到控制字符 \\x16（Windows 终端隐藏输入下按 Ctrl+V 会录入该字符，请改用鼠标右键粘贴或 --save-config）")
    elif any((ord(c) < 0x20 or ord(c) == 0x7F) and c not in (" ", "\t", "\r", "\n") for c in value):
        reasons.append("包含不可见控制字符")
    if any(c in (" ", "\t", "\r", "\n") for c in value):
        reasons.append("包含空格、制表符或换行")
    if any(ord(c) > 0x7F for c in value):
        reasons.append("包含非 ASCII 字符（如中文、全角符号或零宽字符）")
    if not reasons:
        return INVALID_KEY_MESSAGE
    return f"API Key 格式无效（{'；'.join(reasons)}）。请重新复制不含空白或控制字符的完整 Key。"


def prompt_for_key_interactive(cfg_path: Path, base_url: str, model: str, reason: str, allow_prompt: bool = True) -> str:
    """Prompt for a new API key on interactive TTY, save to cfg_path, and return it."""
    if not allow_prompt or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return ""
    print(f"\n{reason}", file=sys.stderr)
    print(f"可前往 {TOPUP_URL} 获取或新建 API Key（输入内容隐藏，直接回车取消）：", file=sys.stderr)
    if os.name == "nt":
        print("提示：Windows 终端隐藏输入下请勿按 Ctrl+V（会变成控制字符 \\x16），请用鼠标右键粘贴，或回车取消后用 --save-config 保存。", file=sys.stderr)
    try:
        new_key = getpass.getpass("请输入 modelflux.cn API Key (sk-...): ").strip()
    except (EOFError, KeyboardInterrupt):
        return ""
    if not new_key:
        return ""
    if not api_key_is_valid(new_key):
        print(f"AUTH_REQUIRED: {describe_invalid_key(new_key)}", file=sys.stderr)
        return ""
    save_user_config(cfg_path, base_url=base_url, api_key=new_key, model=model)
    print(f"已将新 API Key 保存到 {cfg_path}（权限 600）。", file=sys.stderr)
    return new_key


def load_json_config(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def host_of(url: str) -> str:
    return (urllib.parse.urlparse(url.strip()).hostname or "").lower()


def is_private_host(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


TRUSTED_SITE = host_of(DEFAULT_BASE_URL)  # modelflux.cn


def is_trusted_gateway(url: str) -> bool:
    """Hosts whose credentials this skill may reuse implicitly: modelflux.cn (and subdomains) or private/local hosts."""
    host = host_of(url)
    return bool(host) and (host == TRUSTED_SITE or host.endswith("." + TRUSTED_SITE) or is_private_host(host))


def load_codex_fallback() -> list:
    """Return (base_url, api_key) pairs that belong together.

    A key is only ever paired with the base URL it was configured for, so e.g. an official
    OpenAI key in ~/.codex/auth.json is never sent to a different gateway.
    """
    codex_dir = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    pairs = []

    auth_key = ""
    auth_file = codex_dir / "auth.json"
    if auth_file.is_file():
        try:
            auth = json.loads(auth_file.read_text(encoding="utf-8-sig"))
            if isinstance(auth, dict):
                auth_key = str(auth.get("OPENAI_API_KEY") or "")
        except Exception:
            pass

    # Built-in openai provider redirected by OPENAI_BASE_URL: its key is OPENAI_API_KEY or auth.json.
    env_base = os.environ.get("OPENAI_BASE_URL", "").strip()
    env_key = os.environ.get("OPENAI_API_KEY", "") or auth_key
    if env_base and env_key:
        pairs.append((env_base, env_key))

    cfg_file = codex_dir / "config.toml"
    if cfg_file.is_file():
        try:
            import tomllib
            cfg = tomllib.loads(cfg_file.read_text(encoding="utf-8-sig"))
            provider = cfg.get("model_provider")
            providers = cfg.get("model_providers") or {}
            if provider and isinstance(providers.get(provider), dict):
                p = providers[provider]
                base_url = str(p.get("base_url") or "").strip()
                key = str(p.get("experimental_bearer_token") or "")
                env_name = str(p.get("env_key") or "").strip()
                if not key and env_name:
                    key = os.environ.get(env_name, "")
                if not key and not env_name and auth_key and p.get("requires_openai_auth") is True:
                    key = auth_key
                if base_url and key:
                    pairs.append((base_url, key))
        except Exception:
            pass

    return [(b, k) for b, k in pairs if is_trusted_gateway(b)]


def resolve_credentials(explicit_base: str, explicit_key: str, fallback_pairs: list) -> tuple:
    """Pick (base_url, api_key) without ever mixing a key with a base URL from another source."""
    if explicit_key:
        return explicit_base or DEFAULT_BASE_URL, explicit_key
    if explicit_base:
        for b, k in fallback_pairs:
            if host_of(b) == host_of(explicit_base):
                return explicit_base, k
        return explicit_base, ""
    if fallback_pairs:
        return fallback_pairs[0]
    return DEFAULT_BASE_URL, ""


def save_user_config(path: Path, base_url: str, api_key: str, model: str):
    existing = load_json_config(path)
    if base_url:
        existing["base_url"] = base_url.strip()
    if api_key:
        if not api_key_is_valid(api_key):
            raise AuthError(describe_invalid_key(api_key))
        existing["api_key"] = api_key
    if model:
        existing["model"] = model.strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def build_opener(endpoint: str):
    if is_private_host(host_of(endpoint)):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def normalize_edits_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if url.endswith("/v1/images/edits"):
        return url
    if url.endswith("/v1"):
        return f"{url}/images/edits"
    return f"{url}/v1/images/edits"


def encode_multipart(fields: dict, file_field: str, filename: str, content_type: str, data: bytes):
    boundary = f"----PortraitCutout{uuid.uuid4().hex}"
    chunks = []
    for k, v in fields.items():
        if v is None:
            continue
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n".encode("utf-8")
        )
    chunks.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
    )
    chunks.append(data)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def call_edits_api(
    endpoint: str,
    api_key: str,
    image_path: Path,
    model: str,
    prompt: str,
    timeout: float,
    retries: int,
):
    if not api_key_is_valid(api_key):
        raise AuthError(describe_invalid_key(api_key))
    raw = image_path.read_bytes()
    ctype = mimetypes.guess_type(image_path.name)[0] or "application/octet-stream"
    fields = {"model": model, "response_format": "b64_json"}
    if prompt:
        fields["prompt"] = prompt
    body, content_type = encode_multipart(fields, "image", image_path.name, ctype, raw)

    opener = build_opener(endpoint)
    last_err = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            endpoint,
            data=body,
            method="POST",
            headers={
                "Content-Type": content_type,
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "portrait-cutout-api-skill/1.0",
            },
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            items = payload.get("data") or []
            if not items:
                raise RuntimeError(f"Empty data in API response: {payload}")
            item = items[0]
            if "b64_json" in item and item["b64_json"]:
                png_bytes = base64.b64decode(item["b64_json"])
            elif "url" in item and item["url"]:
                with opener.open(item["url"], timeout=timeout) as dl:
                    png_bytes = dl.read()
            else:
                raise RuntimeError(f"No b64_json or url in response item: {item}")
            if not png_bytes.startswith(PNG_MAGIC):
                raise RuntimeError("Returned image is not a valid PNG")
            return png_bytes, payload.get("meta") or {}
        except urllib.error.HTTPError as exc:
            try:
                with exc:
                    err_body = exc.read().decode("utf-8", errors="replace")
            except IncompleteRead as read_error:
                raise RuntimeError(
                    f"HTTP {exc.code}: 错误响应截断（{len(read_error.partial)} bytes read），未重试"
                ) from read_error
            detail = err_body.replace(api_key, "[redacted]")[:300]
            if is_quota_error(exc.code, err_body):
                raise QuotaError(
                    f"账户余额不足或已欠费，请前往 {TOPUP_URL} 登录充值后重试"
                    f"（HTTP {exc.code}: {detail}）"
                ) from exc
            if is_auth_error(exc.code, err_body):
                raise AuthError(
                    f"API Key 无效、已过期或被禁用，请重新输入 {TOPUP_URL} 的有效 API Key"
                    f"（HTTP {exc.code}: {detail}）"
                ) from exc
            # 服务端已收到请求：任何 HTTP 错误都不重发，避免重复计算和重复扣费。
            raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
        except (QuotaError, AuthError):
            raise
        except urllib.error.URLError as exc:
            # 只有连接阶段失败（DNS、拒绝连接等，请求没送达）才允许按 --retries 重试；超时一律不重试。
            if isinstance(exc.reason, (TimeoutError, OSError)) and "timed out" in str(exc.reason).lower():
                raise RuntimeError(f"请求超时（{timeout:.0f}s），未重试: {exc.reason}") from exc
            last_err = f"连接失败: {exc.reason}"
        except TimeoutError as exc:
            raise RuntimeError(f"请求超时（{timeout:.0f}s），未重试") from exc
        except Exception as exc:
            raise RuntimeError(str(exc)) from exc
        if attempt < retries:
            time.sleep(min(2.0 * (attempt + 1), 6.0))
    raise RuntimeError(last_err or "Unknown API error")


def is_previous_output(path: Path, suffix: str, out_dir) -> bool:
    """True for files this tool produced earlier (xxx<suffix>.png or anything under out_dir)."""
    if suffix and path.suffix.lower() == ".png" and path.stem.endswith(suffix):
        return True
    if out_dir is not None:
        try:
            path.relative_to(out_dir)
            return True
        except ValueError:
            pass
    return False


def collect_inputs(inputs, recursive: bool, suffix: str = "", out_dir=None):
    jobs = []
    seen = set()
    for raw in inputs:
        p = Path(raw).expanduser()
        if p.is_file():
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                jobs.append((rp, rp.parent))
        elif p.is_dir():
            root = p.resolve()
            iterator = root.rglob("*") if recursive else root.iterdir()
            for child in sorted(iterator):
                if child.is_file() and child.suffix.lower() in IMAGE_EXTS:
                    rc = child.resolve()
                    if is_previous_output(rc, suffix, out_dir):
                        continue
                    if rc not in seen:
                        seen.add(rc)
                        jobs.append((rc, root))
        else:
            raise FileNotFoundError(f"Input not found: {p}")
    return jobs


def resolve_output_path(src: Path, root: Path, out_dir: Path, suffix: str) -> Path:
    if out_dir is None:
        return src.with_name(f"{src.stem}{suffix}.png")
    try:
        rel = src.relative_to(root)
        target_parent = out_dir / rel.parent
    except ValueError:
        target_parent = out_dir
    return target_parent / f"{src.stem}{suffix}.png"


def process_one(src: Path, dest: Path, endpoint: str, api_key: str, model: str, prompt: str, timeout: float, retries: int, overwrite: bool, skip_existing: bool):
    t0 = time.perf_counter()
    if dest.exists():
        if skip_existing and not overwrite:
            return {"input": str(src), "output": str(dest), "status": "skipped", "elapsed_ms": 0}
        if not overwrite:
            return {"input": str(src), "output": str(dest), "status": "error", "error": f"Refusing to overwrite existing file: {dest}"}

    try:
        png_bytes, meta = call_edits_api(endpoint, api_key, src, model, prompt, timeout, retries)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:8]}.part")
        tmp.write_bytes(png_bytes)
        tmp.replace(dest)
        return {
            "input": str(src),
            "output": str(dest),
            "status": "ok",
            "bytes": len(png_bytes),
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            "server_meta": meta,
        }
    except AuthError as exc:
        return {
            "input": str(src),
            "output": str(dest),
            "status": "error",
            "error_type": "auth",
            "error": str(exc),
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }
    except QuotaError as exc:
        return {
            "input": str(src),
            "output": str(dest),
            "status": "error",
            "error_type": "quota",
            "error": str(exc),
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }
    except Exception as exc:
        return {
            "input": str(src),
            "output": str(dest),
            "status": "error",
            "error_type": "other",
            "error": str(exc),
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="*", help="One or more image files or directories")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help=f"Config JSON path (default: {DEFAULT_CONFIG_PATH})")
    parser.add_argument("--save-config", action="store_true", help="Save --base-url / --api-key / --model into config JSON and exit")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (default: alongside each source image)")
    parser.add_argument("--suffix", default="_cutout", help="Filename suffix before .png (default: _cutout)")
    parser.add_argument("--recursive", "-r", action="store_true", help="Scan input directories recursively")
    parser.add_argument("--model", default="", help="Model name (portrait-cutout-lite, portrait-cutout-fast, or portrait-cutout-hq)")
    parser.add_argument("--bg", default="", help="Optional background color (e.g. #3c78dc, white, blue, red); empty for transparent PNG")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--concurrency", type=int, default=2, help="Parallel API requests (default: 2)")
    parser.add_argument("--timeout", type=float, default=300.0, help="Per-request timeout in seconds (default: 300); timed-out requests are never resent")
    parser.add_argument("--retries", type=int, default=0, help="Retries only when the connection could not be established (default: 0, never resend a delivered request)")
    parser.add_argument("--skip-existing", action="store_true", help="Skip files whose output PNG already exists")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    parser.add_argument("--no-prompt", action="store_true", help="Never block on interactive key prompt; exit with code 3 instead")
    parser.add_argument("--json-report", type=Path, default=None, help="Optional path to save JSON batch report")
    args = parser.parse_args()

    cfg_path = args.config.expanduser()
    if args.save_config:
        cleaned_key = args.api_key.strip() if args.api_key else ""
        if args.api_key and not api_key_is_valid(cleaned_key):
            parser.exit(EXIT_AUTH_ERROR, f"AUTH_REQUIRED: {describe_invalid_key(cleaned_key)}\n")
        save_user_config(
            cfg_path,
            base_url=args.base_url or DEFAULT_BASE_URL,
            api_key=cleaned_key,
            model=args.model or "portrait-cutout-fast",
        )
        print(f"Saved config to {cfg_path}")
        return

    if not args.inputs:
        parser.exit(2, "Provide at least one input image or directory (or use --save-config).\n")

    user_cfg = load_json_config(cfg_path)
    base_url, api_key = resolve_credentials(
        explicit_base=(args.base_url or os.environ.get("PORTRAIT_CUTOUT_API_BASE") or user_cfg.get("base_url") or "").strip(),
        explicit_key=(args.api_key or os.environ.get("PORTRAIT_CUTOUT_API_KEY") or user_cfg.get("api_key") or ""),
        fallback_pairs=load_codex_fallback(),
    )
    model = (
        args.model
        or os.environ.get("PORTRAIT_CUTOUT_MODEL")
        or user_cfg.get("model")
        or "portrait-cutout-fast"
    )

    allow_prompt = not args.no_prompt
    if not api_key_is_valid(api_key):
        reason = (
            describe_invalid_key(api_key) if api_key else "未检测到可用的 API Key。"
        )
        api_key = prompt_for_key_interactive(
            cfg_path, base_url, model,
            reason=reason,
            allow_prompt=allow_prompt,
        )
        if not api_key:
            print(
                f"AUTH_REQUIRED: {reason} 请提示用户输入 {TOPUP_URL} 的 API Key，"
                f"然后执行 `python3 {Path(__file__).name} --save-config --api-key '<KEY>'` 保存后重试。",
                file=sys.stderr,
            )
            sys.exit(EXIT_AUTH_ERROR)

    endpoint = normalize_edits_url(base_url)
    out_dir = args.out_dir.expanduser().resolve() if args.out_dir else None
    try:
        jobs = collect_inputs(args.inputs, recursive=args.recursive, suffix=args.suffix, out_dir=out_dir)
    except FileNotFoundError as exc:
        parser.exit(1, f"{exc}\n")

    if not jobs:
        parser.exit(1, "No supported image files found in inputs.\n")
    workers = max(1, min(args.concurrency, len(jobs)))

    def run_batch(current_key: str, skip_existing_flag: bool):
        batch_results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {}
            for src, root in jobs:
                dest = resolve_output_path(src, root, out_dir, args.suffix)
                fut = pool.submit(
                    process_one,
                    src, dest, endpoint, current_key, model, args.bg,
                    args.timeout, args.retries, args.overwrite, skip_existing_flag,
                )
                future_map[fut] = src
            for fut in concurrent.futures.as_completed(future_map):
                r = fut.result()
                batch_results.append(r)
                if r["status"] == "ok":
                    print(f"[OK] {Path(r['input']).name} -> {r['output']} ({r['elapsed_ms']} ms)")
                elif r["status"] == "skipped":
                    print(f"[SKIP] {Path(r['input']).name} -> {r['output']}")
                else:
                    print(f"[FAIL] {Path(r['input']).name}: {r.get('error')}", file=sys.stderr)
        return batch_results

    results = run_batch(api_key, args.skip_existing)

    # If any auth error occurred on an interactive TTY, prompt once for a new key and retry remaining images.
    auth_errors = [r for r in results if r.get("error_type") == "auth"]
    if auth_errors and allow_prompt and sys.stdin.isatty() and sys.stdout.isatty():
        new_key = prompt_for_key_interactive(
            cfg_path, base_url, model,
            reason=f"当前 API Key 无效、已过期或被禁用：{auth_errors[0].get('error')}",
            allow_prompt=allow_prompt,
        )
        if new_key:
            results = run_batch(new_key, True)
            auth_errors = [r for r in results if r.get("error_type") == "auth"]

    ok_count = sum(1 for r in results if r["status"] == "ok")
    skip_count = sum(1 for r in results if r["status"] == "skipped")
    fail_count = sum(1 for r in results if r["status"] == "error")
    quota_errors = [r for r in results if r.get("error_type") == "quota"]

    print(f"\nSummary: total={len(results)} ok={ok_count} skipped={skip_count} failed={fail_count}")
    if auth_errors:
        print(
            f"AUTH_REQUIRED: 当前 API Key 无效、已过期或被禁用。请提示用户前往 {TOPUP_URL} 获取新 Key 后重新输入，"
            f"并执行 `python3 {Path(__file__).name} --save-config --api-key '<NEW_KEY>'` 保存，再加 --skip-existing 重试。",
            file=sys.stderr,
        )
    if quota_errors:
        print(
            f"QUOTA_REQUIRED: 账户余额不足或已欠费，请前往 {TOPUP_URL} 充值后，加 --skip-existing 续跑未完成的图片。",
            file=sys.stderr,
        )

    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(json.dumps({
            "endpoint": endpoint,
            "model": model,
            "summary": {"total": len(results), "ok": ok_count, "skipped": skip_count, "failed": fail_count},
            "results": results,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    if auth_errors:
        sys.exit(EXIT_AUTH_ERROR)
    if quota_errors:
        sys.exit(EXIT_QUOTA_ERROR)
    if fail_count > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
