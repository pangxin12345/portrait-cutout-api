#!/usr/bin/env python3
"""Batch portrait cutout client calling an OpenAI-compatible /v1/images/edits API (zero third-party deps)."""

import argparse
import base64
import concurrent.futures
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
DEFAULT_CONFIG_PATH = Path.home() / ".portrait-cutout-api.json"
DEFAULT_BASE_URL = "https://modelflux.cn/v1"
TOPUP_URL = "https://modelflux.cn"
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


def is_quota_error(http_code: int, body: str) -> bool:
    if http_code == 402:
        return True
    low = (body or "").lower()
    return any(k in low for k in QUOTA_ERR_KEYWORDS)


def load_json_config(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_codex_fallback() -> tuple:
    """Read base_url and api_key from ~/.codex/{config.toml,auth.json} when available."""
    codex_dir = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    base_url = ""
    api_key = ""

    auth_file = codex_dir / "auth.json"
    if auth_file.is_file():
        try:
            auth = json.loads(auth_file.read_text(encoding="utf-8"))
            if isinstance(auth, dict):
                api_key = str(auth.get("OPENAI_API_KEY") or "").strip()
        except Exception:
            pass

    cfg_file = codex_dir / "config.toml"
    if cfg_file.is_file():
        try:
            import tomllib
            cfg = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
            provider = cfg.get("model_provider")
            providers = cfg.get("model_providers") or {}
            if provider and isinstance(providers.get(provider), dict):
                p = providers[provider]
                base_url = str(p.get("base_url") or "").strip()
                if not api_key:
                    bearer = str(p.get("experimental_bearer_token") or "").strip()
                    if bearer:
                        api_key = bearer
                env_key = str(p.get("env_key") or "").strip()
                if not api_key and env_key:
                    api_key = os.environ.get(env_key, "").strip()
        except Exception:
            pass

    return base_url, api_key


def save_user_config(path: Path, base_url: str, api_key: str, model: str):
    existing = load_json_config(path)
    if base_url:
        existing["base_url"] = base_url
    if api_key:
        existing["api_key"] = api_key
    if model:
        existing["model"] = model
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def build_opener(endpoint: str):
    host = (urllib.parse.urlparse(endpoint).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.startswith(("192.168.", "10.", "172.16.")):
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
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            if is_quota_error(exc.code, err_body):
                last_err = (
                    f"账户余额不足或已欠费，请前往 {TOPUP_URL} 登录充值后重试"
                    f"（HTTP {exc.code}: {err_body}）"
                )
                break
            last_err = f"HTTP {exc.code}: {err_body}"
            if exc.code in (400, 401, 403, 404, 413, 422):
                break
        except Exception as exc:
            last_err = str(exc)
        if attempt < retries:
            time.sleep(min(2.0 * (attempt + 1), 6.0))
    raise RuntimeError(last_err or "Unknown API error")


def collect_inputs(inputs, recursive: bool):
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
    except Exception as exc:
        return {
            "input": str(src),
            "output": str(dest),
            "status": "error",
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
    parser.add_argument("--model", default="", help="Model name (portrait-cutout-fast or portrait-cutout-hq)")
    parser.add_argument("--bg", default="", help="Optional background color (e.g. #3c78dc, white, blue, red); empty for transparent PNG")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--concurrency", type=int, default=2, help="Parallel API requests (default: 2)")
    parser.add_argument("--timeout", type=float, default=180.0, help="Per-request timeout in seconds (default: 180)")
    parser.add_argument("--retries", type=int, default=2, help="Retries on transient errors (default: 2)")
    parser.add_argument("--skip-existing", action="store_true", help="Skip files whose output PNG already exists")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing output files")
    parser.add_argument("--json-report", type=Path, default=None, help="Optional path to save JSON batch report")
    args = parser.parse_args()

    cfg_path = args.config.expanduser()
    if args.save_config:
        save_user_config(
            cfg_path,
            base_url=args.base_url or DEFAULT_BASE_URL,
            api_key=args.api_key,
            model=args.model or "portrait-cutout-fast",
        )
        print(f"Saved config to {cfg_path}")
        return

    if not args.inputs:
        parser.exit(2, "Provide at least one input image or directory (or use --save-config).\n")

    user_cfg = load_json_config(cfg_path)
    codex_base, codex_key = load_codex_fallback()

    base_url = (
        args.base_url
        or os.environ.get("PORTRAIT_CUTOUT_API_BASE")
        or user_cfg.get("base_url")
        or os.environ.get("OPENAI_BASE_URL")
        or codex_base
        or DEFAULT_BASE_URL
    )
    api_key = (
        args.api_key
        or os.environ.get("PORTRAIT_CUTOUT_API_KEY")
        or user_cfg.get("api_key")
        or os.environ.get("OPENAI_API_KEY")
        or codex_key
        or ""
    )
    model = (
        args.model
        or os.environ.get("PORTRAIT_CUTOUT_MODEL")
        or user_cfg.get("model")
        or "portrait-cutout-fast"
    )

    if not api_key:
        parser.exit(
            2,
            f"Missing API key. Save once with:\n"
            f"  python3 {Path(__file__).name} --save-config --api-key 'sk-...'\n"
            f"or set PORTRAIT_CUTOUT_API_KEY / OPENAI_API_KEY.\n",
        )

    endpoint = normalize_edits_url(base_url)
    try:
        jobs = collect_inputs(args.inputs, recursive=args.recursive)
    except FileNotFoundError as exc:
        parser.exit(1, f"{exc}\n")

    if not jobs:
        parser.exit(1, "No supported image files found in inputs.\n")

    out_dir = args.out_dir.expanduser().resolve() if args.out_dir else None
    workers = max(1, min(args.concurrency, len(jobs)))
    results = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {}
        for src, root in jobs:
            dest = resolve_output_path(src, root, out_dir, args.suffix)
            fut = pool.submit(
                process_one,
                src, dest, endpoint, api_key, model, args.bg,
                args.timeout, args.retries, args.overwrite, args.skip_existing,
            )
            future_map[fut] = src
        for fut in concurrent.futures.as_completed(future_map):
            r = fut.result()
            results.append(r)
            if r["status"] == "ok":
                print(f"[OK] {Path(r['input']).name} -> {r['output']} ({r['elapsed_ms']} ms)")
            elif r["status"] == "skipped":
                print(f"[SKIP] {Path(r['input']).name} -> {r['output']}")
            else:
                print(f"[FAIL] {Path(r['input']).name}: {r.get('error')}", file=sys.stderr)

    ok_count = sum(1 for r in results if r["status"] == "ok")
    skip_count = sum(1 for r in results if r["status"] == "skipped")
    fail_count = sum(1 for r in results if r["status"] == "error")
    print(f"\nSummary: total={len(results)} ok={ok_count} skipped={skip_count} failed={fail_count}")
    if any("欠费" in str(r.get("error", "")) or "余额不足" in str(r.get("error", "")) for r in results):
        print(f"提示：账户余额不足或已欠费，请前往 {TOPUP_URL} 充值后，加 --skip-existing 续跑未完成的图片。", file=sys.stderr)

    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(json.dumps({
            "endpoint": endpoint,
            "model": model,
            "summary": {"total": len(results), "ok": ok_count, "skipped": skip_count, "failed": fail_count},
            "results": results,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    if fail_count > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
