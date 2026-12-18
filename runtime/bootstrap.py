#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import importlib.metadata
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path


APP_DIR = Path("/app")
DATA_DIR = Path("/data")
VENV_DIR = DATA_DIR / "venv"
CONFIG_PATH = APP_DIR / "nexelpy.toml"
NGINX_CONF = Path("/etc/nginx/conf.d/default.conf")
SUPERVISOR_CONF = Path("/tmp/nexelpy-supervisord.conf")
RUNTIME_VERSION_FILE = Path("/opt/nexelpy-runtime/VERSION")

ENTRY_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
    r":[A-Za-z_][A-Za-z0-9_]*$"
)
SIZE_RE = re.compile(r"^\d+[kKmMgG]?$")
TIMEOUT_RE = re.compile(r"^\d+(?:ms|s|m|h)?$")


def log(message: str) -> None:
    print(f"[nexelpy-runtime] {message}", flush=True)


def fail(message: str) -> None:
    print(f"[nexelpy-runtime] ERROR: {message}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def log_versions() -> None:
    try:
        runtime_version = RUNTIME_VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        runtime_version = "unknown"

    try:
        nexelpy_version = importlib.metadata.version("nexelpy")
    except importlib.metadata.PackageNotFoundError:
        nexelpy_version = "unknown"

    log(f"runtime version: {runtime_version} (nexelpy {nexelpy_version})")


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        log("nexelpy.toml not found; using defaults")
        return {}

    try:
        with CONFIG_PATH.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        fail(f"invalid nexelpy.toml: {exc}")


def log_app_contents() -> None:
    log(f"app directory: {APP_DIR} (uid={os.getuid()}, cwd={Path.cwd()})")
    if not APP_DIR.exists():
        log("app directory does not exist")
        return

    try:
        entries = sorted(APP_DIR.iterdir(), key=lambda path: path.name)
    except OSError as exc:
        log(f"cannot read app directory: {exc}")
        return

    if not entries:
        log("app directory is empty")
        return

    for entry in entries:
        try:
            if entry.is_dir():
                log(f"  /app/{entry.name}/ (dir)")
            else:
                log(f"  /app/{entry.name} (file, {entry.stat().st_size} bytes)")
        except OSError as exc:
            log(f"  /app/{entry.name} (unreadable: {exc})")


def log_missing_entry(entry: str) -> None:
    module = entry.split(":", 1)[0]
    module_path = APP_DIR / Path(*module.split("."))
    if module_path.with_suffix(".py").is_file() or (module_path / "__init__.py").is_file():
        return
    log(f"WARNING: entry module not found: {module_path.with_suffix('.py')}")


def log_app_writable() -> None:
    probe = APP_DIR / ".nexelpy-write-test"
    try:
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        log(f"WARNING: /app is NOT writable: {exc}")
    else:
        log("/app is writable")


def validate_entry(entry: object) -> str:
    if not isinstance(entry, str) or not ENTRY_RE.match(entry):
        fail(
            'project.entry must look like "main:app" '
            "(python module path + colon + ASGI app name)"
        )
    return entry


def validate_port(value: object, name: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        fail(f"{name} must be an integer port")
    if not 1 <= port <= 65535:
        fail(f"{name} must be between 1 and 65535")
    return port


def validate_size(value: object, name: str, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not SIZE_RE.match(value.strip()):
        fail(f"{name} must look like 50m, 512k, or 1g")
    return value.strip()


def validate_timeout(value: object, name: str, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not TIMEOUT_RE.match(value.strip()):
        fail(f"{name} must look like 300s, 5m, or 60000ms")
    return value.strip()


def validate_ip_rule(rule: object, name: str) -> str:
    if not isinstance(rule, str):
        fail(f"{name} entries must be strings")
    value = rule.strip()
    if value == "all":
        return value
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError as exc:
        fail(f"{name} contains an invalid IP/CIDR: {value!r} ({exc})")
    return value


def read_requirements(project: dict) -> str:
    parts: list[str] = []

    requirements_path = project.get("requirements")
    if requirements_path:
        if not isinstance(requirements_path, str):
            fail("project.requirements must be a path string")
        path = Path(requirements_path)
        if not path.is_absolute():
            path = APP_DIR / path
        if not path.exists():
            fail(f"requirements file not found: {path}")
        parts.append(path.read_text(encoding="utf-8"))

    dependencies = project.get("dependencies", [])
    if dependencies:
        if not isinstance(dependencies, list) or not all(
            isinstance(item, str) and item.strip() for item in dependencies
        ):
            fail("project.dependencies must be a list of non-empty strings")
        parts.append("\n".join(item.strip() for item in dependencies))

    return "\n".join(part.strip() for part in parts if part.strip())


def resolve_requirements_path(project: dict) -> Path | None:
    requirements_path = project.get("requirements")
    if not requirements_path:
        return None
    if not isinstance(requirements_path, str):
        fail("project.requirements must be a path string")
    path = Path(requirements_path)
    if not path.is_absolute():
        path = APP_DIR / path
    if not path.exists():
        fail(f"requirements file not found: {path}")
    return path


def install_dependencies(project: dict) -> None:
    requirements = read_requirements(project)
    digest = hashlib.sha256(
        (requirements + "\n" + sys.version).encode("utf-8")
    ).hexdigest()
    marker = VENV_DIR / ".nexelpy-deps-hash"

    if (
        (VENV_DIR / "bin" / "python").exists()
        and marker.exists()
        and marker.read_text(encoding="utf-8").strip() == digest
    ):
        log("dependencies unchanged; reusing /data/venv")
        return

    log("creating project virtualenv at /data/venv")
    if VENV_DIR.exists():
        shutil.rmtree(VENV_DIR)

    subprocess.run(
        [
            sys.executable,
            "-m",
            "venv",
            "--system-site-packages",
            str(VENV_DIR),
        ],
        check=True,
    )

    if requirements:
        requirements_file = resolve_requirements_path(project)
        tmp_requirements: Path | None = None
        if requirements_file is None or project.get("dependencies"):
            tmp_requirements = Path("/tmp/nexelpy-requirements.txt")
            tmp_requirements.write_text(requirements + "\n", encoding="utf-8")
            requirements_file = tmp_requirements

        log("installing project dependencies")
        try:
            subprocess.run(
                [
                    str(VENV_DIR / "bin" / "python"),
                    "-m",
                    "pip",
                    "install",
                    "--no-cache-dir",
                    "-r",
                    str(requirements_file),
                ],
                check=True,
            )
        finally:
            if tmp_requirements:
                tmp_requirements.unlink(missing_ok=True)
    else:
        log("no project dependencies configured")

    marker.write_text(digest + "\n", encoding="utf-8")


def build_static_locations() -> list[str]:
    return [
        "\n".join(
            [
                "    location ^~ /static/ {",
                "        alias /app/static/;",
                "        autoindex off;",
                "        access_log off;",
                "        expires 7d;",
                '        add_header Cache-Control "public";',
                "    }",
            ]
        ),
        "\n".join(
            [
                "    location ~* \\.(css|js|html)$ {",
                "        root /app;",
                "        try_files $uri =404;",
                "        access_log off;",
                "        expires 7d;",
                '        add_header Cache-Control "public";',
                "    }",
            ]
        ),
    ]


def build_proxy_block(nginx_cfg: dict, forwarded_proto: str) -> str:
    read_timeout = validate_timeout(
        nginx_cfg.get("proxy_read_timeout"), "nginx.proxy_read_timeout", "300s"
    )
    send_timeout = validate_timeout(
        nginx_cfg.get("proxy_send_timeout"), "nginx.proxy_send_timeout", "300s"
    )
    connect_timeout = validate_timeout(
        nginx_cfg.get("proxy_connect_timeout"),
        "nginx.proxy_connect_timeout",
        "60s",
    )

    return "\n".join(
        [
            "    location / {",
            "        proxy_pass http://127.0.0.1:18000;",
            "        proxy_http_version 1.1;",
            "        proxy_set_header Host $host;",
            "        proxy_set_header X-Real-IP $remote_addr;",
            "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
            f"        proxy_set_header X-Forwarded-Proto {forwarded_proto};",
            "        proxy_set_header Upgrade $http_upgrade;",
            "        proxy_set_header Connection $connection_upgrade;",
            f"        proxy_read_timeout {read_timeout};",
            f"        proxy_send_timeout {send_timeout};",
            f"        proxy_connect_timeout {connect_timeout};",
            "    }",
        ]
    )


def build_server_block(
    *,
    listen_port: int,
    nginx_cfg: dict,
    static_blocks: list[str],
    tls_cert: Path | None = None,
    tls_key: Path | None = None,
    redirect_to_https: bool = False,
) -> str:
    lines = [f"    listen {listen_port}" + (" ssl" if tls_cert else "") + ";"]
    lines.append("    server_name _;")
    lines.append("    server_tokens off;")

    if tls_cert and tls_key:
        lines.append(f"    ssl_certificate {tls_cert};")
        lines.append(f"    ssl_certificate_key {tls_key};")
        lines.append("    ssl_protocols TLSv1.2 TLSv1.3;")

    if redirect_to_https:
        lines.append("    return 301 https://$host$request_uri;")
    else:
        body_size = validate_size(
            nginx_cfg.get("client_max_body_size"),
            "nginx.client_max_body_size",
            "50m",
        )
        lines.append(f"    client_max_body_size {body_size};")

        allow = nginx_cfg.get("allow", [])
        deny = nginx_cfg.get("deny", [])
        if allow and not isinstance(allow, list):
            fail("nginx.allow must be a list")
        if deny and not isinstance(deny, list):
            fail("nginx.deny must be a list")
        for rule in allow or []:
            lines.append(f"    allow {validate_ip_rule(rule, 'nginx.allow')};")
        for rule in deny or []:
            lines.append(f"    deny {validate_ip_rule(rule, 'nginx.deny')};")

        if nginx_cfg.get("gzip", True):
            lines.extend(
                [
                    "    gzip on;",
                    "    gzip_vary on;",
                    "    gzip_min_length 1024;",
                    "    gzip_types text/plain text/css application/json "
                    "application/javascript application/xml image/svg+xml;",
                ]
            )

        lines.extend(static_blocks)
        lines.append("    location ~ /\\.(?!well-known) { deny all; }")
        forwarded_proto = "$scheme" if tls_cert else "$forwarded_proto"
        lines.append(build_proxy_block(nginx_cfg, forwarded_proto))

    return "server {\n" + "\n".join(lines) + "\n}"


def build_nginx_config(cfg: dict) -> str:
    nginx_cfg = cfg.get("nginx", {})
    tls_cfg = cfg.get("tls", {})
    if not isinstance(nginx_cfg, dict):
        fail("[nginx] must be a TOML table")
    if not isinstance(tls_cfg, dict):
        fail("[tls] must be a TOML table")

    port = validate_port(os.environ.get("PORT", "80"), "PORT")
    tls_port = validate_port(os.environ.get("TLS_PORT", "8443"), "TLS_PORT")

    cert = Path(tls_cfg.get("cert", "/data/certs/fullchain.pem"))
    key = Path(tls_cfg.get("key", "/data/certs/privkey.pem"))
    mode = str(
        os.environ.get("NEXELPY_TLS_MODE") or tls_cfg.get("mode", "auto")
    ).strip().lower()

    if mode not in {"auto", "mounted", "external", "off"}:
        fail("tls.mode must be auto, mounted, external, or off")

    if mode == "mounted" and not (cert.is_file() and key.is_file()):
        fail(f"TLS mounted mode requires cert and key at {cert} and {key}")

    tls_active = mode == "mounted" or (
        mode == "auto" and cert.is_file() and key.is_file()
    )

    static_blocks = build_static_locations()

    header = "\n".join(
        [
            "map $http_upgrade $connection_upgrade {",
            "    default upgrade;",
            '    "" close;',
            "}",
            "map $http_x_forwarded_proto $forwarded_proto {",
            "    default $http_x_forwarded_proto;",
            "    \"\" $scheme;",
            "}",
        ]
    )

    servers: list[str] = []
    if tls_active:
        if port == tls_port:
            fail("PORT and TLS_PORT must be different when TLS is enabled")
        redirect = bool(tls_cfg.get("redirect", False))
        servers.append(
            build_server_block(
                listen_port=port,
                nginx_cfg=nginx_cfg,
                static_blocks=static_blocks,
                redirect_to_https=redirect,
            )
        )
        servers.append(
            build_server_block(
                listen_port=tls_port,
                nginx_cfg=nginx_cfg,
                static_blocks=static_blocks,
                tls_cert=cert,
                tls_key=key,
            )
        )
    else:
        servers.append(
            build_server_block(
                listen_port=port,
                nginx_cfg=nginx_cfg,
                static_blocks=static_blocks,
            )
        )

    result = header + "\n\n" + "\n\n".join(servers) + "\n"
    NGINX_CONF.write_text(result, encoding="utf-8")

    log(
        f"nginx configured: http={port}, tls={tls_port if tls_active else 'off'}, "
        f"tls_mode={'mounted' if tls_active else mode}"
    )
    return result


def build_supervisor_config(entry: str) -> None:
    content = f"""[supervisord]
nodaemon=true
logfile=/dev/null
logfile_maxbytes=0
pidfile=/tmp/nexelpy-supervisord.pid

[program:uvicorn]
command=/data/venv/bin/python -m uvicorn {entry} --host 127.0.0.1 --port 18000 --proxy-headers --forwarded-allow-ips=127.0.0.1
directory=/app
autostart=true
autorestart=true
startsecs=1
stopasgroup=true
killasgroup=true
stdout_logfile=/dev/stdout
stdout_logfile_maxbytes=0
stderr_logfile=/dev/stderr
stderr_logfile_maxbytes=0
environment=PYTHONUNBUFFERED="1",PYTHONDONTWRITEBYTECODE="1",PYTHONPATH="/app"

[program:nginx]
command=nginx -c /etc/nginx/nginx.conf -g "daemon off;"
autostart=true
autorestart=true
startsecs=1
stopasgroup=true
killasgroup=true
stdout_logfile=/dev/stdout
stdout_logfile_maxbytes=0
stderr_logfile=/dev/stderr
stderr_logfile_maxbytes=0
"""
    SUPERVISOR_CONF.write_text(content, encoding="utf-8")


def validate_nginx_config() -> None:
    result = subprocess.run(
        ["nginx", "-t", "-c", "/etc/nginx/nginx.conf"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        fail(f"nginx config validation failed:\n{result.stderr or result.stdout}")


def main() -> None:
    log_versions()
    log_app_contents()
    log_app_writable()
    cfg = load_config()
    project = cfg.get("project", {})
    if not isinstance(project, dict):
        fail("[project] must be a TOML table")

    entry = validate_entry(project.get("entry", "main:app"))
    log(f"project entry: {entry}")
    log_missing_entry(entry)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    install_dependencies(project)
    build_nginx_config(cfg)
    validate_nginx_config()
    build_supervisor_config(entry)
    log("bootstrap complete")


if __name__ == "__main__":
    main()
