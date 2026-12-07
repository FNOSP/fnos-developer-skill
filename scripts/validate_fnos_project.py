#!/usr/bin/env python3
"""Heuristic validator for a flyNAS fnOS application project.

This tool checks common package structure, configuration, API scope, gateway,
and security mistakes. It does not replace `fnpack build` or device testing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import struct
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

SEVERITY_RANK = {"blocker": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
KNOWN_SCOPES = {
    "trim.file.sharedAccess",
    "trim.file.userAccess",
    "trim.file.userAcl",
    "trim.file.path",
    "trim.system.getPlatformConfig",
}
TEXT_SUFFIXES = {
    "", ".sh", ".bash", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".json", ".html", ".htm", ".css", ".py", ".java", ".go", ".rs",
    ".yaml", ".yml", ".toml", ".ini", ".conf", ".cgi", ".md",
}
MAX_SCAN_BYTES = 2 * 1024 * 1024
WIZARD_NAMES = ("install", "upgrade", "uninstall", "config")


def version_tuple(value: str) -> tuple[int, ...]:
    """Parse the numeric prefix of an fnOS version for minimum-version checks."""
    match = re.match(r"\s*(\d+(?:\.\d+)*)", value)
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def version_before(value: str, minimum: str) -> bool:
    current = version_tuple(value)
    target = version_tuple(minimum)
    if not current:
        return True
    width = max(len(current), len(target))
    return current + (0,) * (width - len(current)) < target + (0,) * (width - len(target))


@dataclass(frozen=True)
class Issue:
    severity: str
    code: str
    path: str
    message: str


class Validator:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.issues: list[Issue] = []
        self.manifest: dict[str, str] = {}
        self.privilege: dict[str, Any] = {}
        self.resource: dict[str, Any] = {}
        self.ui_config: dict[str, Any] | None = None
        self.startup_port_fields: set[str] = set()
        self.text_files: dict[Path, str] = {}

    def add(self, severity: str, code: str, path: Path | str, message: str) -> None:
        if isinstance(path, Path):
            try:
                display = str(path.relative_to(self.root))
            except ValueError:
                display = str(path)
        else:
            display = path
        self.issues.append(Issue(severity, code, display, message))

    def run(self) -> list[Issue]:
        if not self.root.is_dir():
            self.add("blocker", "project.not_directory", self.root, "项目路径不存在或不是目录。")
            return self.issues

        self._scan_text_files()
        self._check_required_structure()
        self._check_manifest()
        self._check_json_configs()
        self._check_service_ports_and_timezone()
        self._check_privilege()
        self._check_resource_and_scopes()
        self._check_ui_config()
        self._check_lifecycle_scripts()
        self._check_icons()
        self._check_sdk_and_api_usage()
        self._check_security_patterns()

        self.issues.sort(key=lambda i: (SEVERITY_RANK[i.severity], i.path, i.code))
        return self.issues

    def _scan_text_files(self) -> None:
        for path in self.root.rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                if path.stat().st_size > MAX_SCAN_BYTES:
                    continue
            except OSError:
                continue
            if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in {
                "manifest", "privilege", "resource", "config", "main",
                "install_init", "install_callback", "upgrade_init",
                "upgrade_callback", "uninstall_init", "uninstall_callback",
                "config_init", "config_callback", "install", "upgrade",
                "uninstall",
            }:
                continue
            try:
                self.text_files[path] = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue

    def _check_required_structure(self) -> None:
        required_files = [
            self.root / "manifest",
            self.root / "config" / "privilege",
            self.root / "config" / "resource",
            self.root / "ICON.PNG",
            self.root / "ICON_256.PNG",
        ]
        required_dirs = [self.root / "app", self.root / "cmd", self.root / "wizard"]
        for path in required_files:
            if not path.is_file():
                self.add("blocker", "structure.missing_file", path, "fnpack 基础结构缺少必需文件。")
        for path in required_dirs:
            if not path.is_dir():
                self.add("blocker", "structure.missing_dir", path, "fnpack 基础结构缺少必需目录。")

    @staticmethod
    def _parse_manifest(text: str) -> tuple[dict[str, str], list[str]]:
        result: dict[str, str] = {}
        errors: list[str] = []
        for number, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                errors.append(f"第 {number} 行缺少 '='")
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                errors.append(f"第 {number} 行字段名非法: {key!r}")
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                value = value[1:-1]
            if key in result:
                errors.append(f"第 {number} 行字段重复: {key}")
            result[key] = value
        return result, errors

    def _check_manifest(self) -> None:
        path = self.root / "manifest"
        text = self.text_files.get(path)
        if text is None:
            return
        self.manifest, errors = self._parse_manifest(text)
        for error in errors:
            self.add("high", "manifest.syntax", path, error)

        required = ["appname", "version", "display_name", "source"]
        for field in required:
            if not self.manifest.get(field):
                self.add("blocker", "manifest.missing_field", path, f"缺少基础字段 {field}。")

        appname = self.manifest.get("appname", "")
        if appname and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", appname):
            self.add("medium", "manifest.appname_format", path, "appname 含非常规字符；确认与系统命名规则和路径一致。")
        if self.manifest.get("source") and self.manifest.get("source") != "thirdparty":
            self.add("medium", "manifest.source", path, "第三方应用通常应使用 source=thirdparty。")
        platform = self.manifest.get("platform", "x86")
        if "platform" not in self.manifest:
            self.add("info", "manifest.platform_default", path, "未声明 platform，系统默认 x86；建议显式声明实际支持架构。")
        if platform not in {"x86", "arm", "all"}:
            self.add("high", "manifest.platform", path, "platform 应为 x86、arm 或 all。")
        if platform == "all" and self._has_native_binaries():
            self.add("high", "manifest.platform_all_native", path, "发现疑似原生二进制，但 platform=all；请按目标架构构建并声明。")

        if self.manifest.get("desktop_uidir") or self.manifest.get("desktop_applaunchname"):
            ui_dir = self._ui_directory()
            if not ui_dir.is_dir():
                self.add("blocker", "manifest.desktop_uidir_missing", ui_dir, "manifest 声明的 desktop_uidir 目录不存在。")
            elif not (ui_dir / "config").is_file():
                self.add("high", "ui.config_missing", ui_dir / "config", "桌面 UI 目录缺少入口 config。")

        ctl_stop = self.manifest.get("ctl_stop", "").lower()
        if ctl_stop != "false" and not (self.root / "cmd" / "main").is_file():
            self.add("high", "manifest.ctl_without_main", path, "应用保留运行控制，但缺少 cmd/main。")

    def _ui_directory(self) -> Path:
        return self.root / "app" / (self.manifest.get("desktop_uidir") or "ui")

    def _check_service_ports_and_timezone(self) -> None:
        manifest_path = self.root / "manifest"
        service_port = self.manifest.get("service_port", "")
        for variable in re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", service_port):
            if variable not in self.startup_port_fields:
                self.add(
                    "high", "manifest.service_port_wizard_missing", manifest_path,
                    f"service_port 引用向导变量 {variable}，但安装、升级和配置向导均未声明对应输入项。",
                )
        if service_port and self.manifest.get("checkport", "true").lower() == "false":
            self.add("medium", "manifest.checkport_disabled", manifest_path, "声明 service_port 但关闭 checkport；确认端口冲突不会导致错误服务或启动失败。")

        if not version_before(self.manifest.get("os_min_version", ""), "1.2.1200"):
            return

        uses_new_port_syntax = "," in service_port or "${" in service_port
        timezone_sources = {
            path: content for path, content in self.text_files.items()
            if "TRIM_SYS_TIMEZONE" in content and path.suffix.lower() != ".md"
        }
        # Only treat an unescaped Compose substitution without a fallback as
        # a confirmed requirement. Other source mentions need manual review.
        uses_timezone = any(
            re.search(r"(?<!\$)\$\{TRIM_SYS_TIMEZONE\}(?!\w)", line.split(" #", 1)[0])
            for path, content in timezone_sources.items()
            if path.name in {"compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml"}
            for line in content.splitlines()
            if not line.lstrip().startswith("#")
        )
        features = []
        if uses_new_port_syntax:
            features.append("多端口/向导端口")
        if uses_timezone:
            features.append("TRIM_SYS_TIMEZONE")
        if features:
            self.add(
                "high", "manifest.min_version_1200", manifest_path,
                f"使用 {'、'.join(features)}，必须设置 os_min_version>=1.2.1200。",
            )
        if timezone_sources and not uses_timezone:
            self.add(
                "medium", "manifest.timezone_version_review", manifest_path,
                "发现 TRIM_SYS_TIMEZONE，请确认运行时使用该变量时已提供旧系统回退，或设置 os_min_version>=1.2.1200。",
            )

    def _has_native_binaries(self) -> bool:
        app_dir = self.root / "app"
        if not app_dir.is_dir():
            return False
        for path in app_dir.rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                head = path.read_bytes()[:4]
            except OSError:
                continue
            if head == b"\x7fELF" or head[:2] == b"MZ":
                return True
        return False

    def _load_json(self, path: Path, severity: str = "blocker") -> dict[str, Any] | list[Any] | None:
        text = self.text_files.get(path)
        if text is None:
            return None
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            self.add(severity, "json.invalid", path, f"JSON 解析失败：第 {exc.lineno} 行第 {exc.colno} 列。")
            return None
        return value

    def _check_json_configs(self) -> None:
        privilege_path = self.root / "config" / "privilege"
        resource_path = self.root / "config" / "resource"
        privilege = self._load_json(privilege_path)
        resource = self._load_json(resource_path)
        if isinstance(privilege, dict):
            self.privilege = privilege
        elif privilege is not None:
            self.add("blocker", "privilege.not_object", privilege_path, "config/privilege 顶层必须是 JSON 对象。")
        if isinstance(resource, dict):
            self.resource = resource
        elif resource is not None:
            self.add("blocker", "resource.not_object", resource_path, "config/resource 顶层必须是 JSON 对象。")

        ui_path = self._ui_directory() / "config"
        ui = self._load_json(ui_path, severity="high")
        if isinstance(ui, dict):
            self.ui_config = ui
        elif ui is not None:
            self.add("high", "ui.not_object", ui_path, "app UI config 顶层必须是 JSON 对象。")

        for wizard_name in WIZARD_NAMES:
            path = self.root / "wizard" / wizard_name
            value = self._load_json(path, severity="high")
            if isinstance(value, list):
                if wizard_name != "uninstall":
                    self._collect_startup_port_fields(value)
            elif value is not None:
                self.add("high", "wizard.not_array", path, "向导文件顶层必须是步骤数组。")

    def _collect_startup_port_fields(self, steps: list[Any]) -> None:
        for step in steps:
            if not isinstance(step, dict) or not isinstance(step.get("items"), list):
                continue
            for item in step["items"]:
                if not isinstance(item, dict):
                    continue
                field, input_type = item.get("field"), item.get("type")
                if isinstance(field, str) and isinstance(input_type, str) and input_type != "tips":
                    self.startup_port_fields.add(field)

    def _check_privilege(self) -> None:
        if not self.privilege:
            return
        path = self.root / "config" / "privilege"
        defaults = self.privilege.get("defaults")
        if not isinstance(defaults, dict):
            self.add("high", "privilege.defaults", path, "缺少 defaults 对象。")
            return
        run_as = defaults.get("run-as")
        if run_as == "root":
            self.add("blocker", "privilege.root", path, "run-as=root 或长期 root 网络服务不能上架；改用包用户，并用最小附加组/资源声明满足权限。")
        elif run_as != "package":
            self.add("medium", "privilege.run_as", path, "大多数应用应使用 defaults.run-as=package。")

        groups = self.privilege.get("join-groups", [])
        if groups and not isinstance(groups, list):
            self.add("high", "privilege.join_groups_type", path, "join-groups 应为字符串数组。")
        elif isinstance(groups, list):
            for group in groups:
                if not isinstance(group, str) or not group:
                    self.add("high", "privilege.join_groups_value", path, "join-groups 含非法值。")
            if groups:
                self.add("low", "privilege.join_groups_review", path, f"确认附加用户组均为必要项：{groups!r}。")

    def _check_resource_and_scopes(self) -> None:
        if not self.resource:
            return
        path = self.root / "config" / "resource"
        scopes = self.resource.get("api-scope", [])
        if scopes and not isinstance(scopes, list):
            self.add("blocker", "scope.not_array", path, "api-scope 必须是字符串数组。")
            return
        if isinstance(scopes, list):
            seen: set[str] = set()
            for scope in scopes:
                if not isinstance(scope, str):
                    self.add("high", "scope.non_string", path, "api-scope 含非字符串值。")
                    continue
                if scope in seen:
                    self.add("low", "scope.duplicate", path, f"重复 Scope：{scope}。")
                seen.add(scope)
                if scope not in KNOWN_SCOPES:
                    self.add("medium", "scope.unknown", path, f"当前 Skill 未收录 Scope：{scope}；请核对最新官方文档。")

        shares = self.resource.get("data-share")
        if isinstance(shares, dict):
            items = shares.get("shares", [])
            if not isinstance(items, list):
                self.add("high", "resource.shares_type", path, "data-share.shares 应为数组。")
            else:
                names: set[str] = set()
                for item in items:
                    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                        self.add("high", "resource.share_item", path, "共享目录项必须包含字符串 name。")
                        continue
                    name = item["name"]
                    if name.startswith("/") or ".." in name.split("/"):
                        self.add("high", "resource.share_name", path, f"共享目录名称不应是绝对路径或包含 '..'：{name}。")
                    if name in names:
                        self.add("medium", "resource.share_duplicate", path, f"共享目录重复：{name}。")
                    names.add(name)

        docker = self.resource.get("docker-project")
        if isinstance(docker, dict):
            projects = docker.get("projects", [])
            if isinstance(projects, list):
                for project in projects:
                    if not isinstance(project, dict):
                        continue
                    rel = project.get("path")
                    if isinstance(rel, str):
                        compose_dir = self.root / "app" / rel
                        if not (compose_dir / "docker-compose.yaml").is_file():
                            self.add("high", "docker.compose_missing", compose_dir / "docker-compose.yaml", "docker-project 指向目录缺少 docker-compose.yaml。")

    def _check_ui_config(self) -> None:
        if self.ui_config is None:
            return
        path = self._ui_directory() / "config"
        urls = self.ui_config.get(".url")
        if not isinstance(urls, dict) or not urls:
            self.add("high", "ui.urls_missing", path, "入口配置缺少非空 .url 对象。")
            return

        launch = self.manifest.get("desktop_applaunchname")
        if launch and launch not in urls:
            self.add("high", "ui.launch_missing", path, "desktop_applaunchname 未匹配任何入口 ID。")

        appname = self.manifest.get("appname", "")
        for entry_id, entry in urls.items():
            if not isinstance(entry, dict):
                self.add("high", "ui.entry_type", path, f"入口 {entry_id} 必须是对象。")
                continue
            if appname and not str(entry_id).lower().startswith(appname.lower()):
                self.add("low", "ui.entry_prefix", path, f"入口 ID {entry_id} 建议使用 appname 前缀。")
            if entry.get("type") not in ("iframe", "url"):
                self.add("medium", "ui.entry_type_value", path, f"入口 {entry_id} 的 type 应为 iframe 或 url。")
            url = entry.get("url")
            if isinstance(url, str):
                try:
                    url_path = urlsplit(url).path
                except ValueError:
                    self.add("high", "ui.url_invalid", path, f"入口 {entry_id} 的 url 无法解析。")
                else:
                    if url_path.startswith("/cgi/ThirdParty/"):
                        self.add("high", "cgi.obsolete", path, f"入口 {entry_id} 使用已移除的 index.cgi 方案；请迁移到统一网关。")

            prefix = entry.get("gatewayPrefix")
            socket = entry.get("gatewaySocket")
            if prefix is not None or socket is not None:
                if not isinstance(prefix, str) or not prefix.startswith("/app/"):
                    self.add("high", "gateway.prefix", path, f"入口 {entry_id} 的 gatewayPrefix 应以 /app/ 开头。")
                if isinstance(prefix, str) and "." in prefix:
                    self.add("medium", "gateway.prefix_dot", path, f"入口 {entry_id} 的公开网关路径应避免点号。")
                if not isinstance(socket, str) or not socket or "/" in socket or "\\" in socket:
                    self.add("high", "gateway.socket", path, f"入口 {entry_id} 的 gatewaySocket 只应填写 Socket 文件名。")
                if entry.get("url") != prefix:
                    self.add("medium", "gateway.url_mismatch", path, f"入口 {entry_id} 的 url 通常应与 gatewayPrefix 一致。")

            if "feature" in entry:
                self._check_app_feature(path, entry_id, entry["feature"])

            icon = entry.get("icon")
            if isinstance(icon, str) and "{0}" in icon:
                for size in (64, 256):
                    icon_path = path.parent / icon.replace("{0}", str(size))
                    if not icon_path.is_file():
                        self.add("medium", "ui.icon_missing", icon_path, f"入口 {entry_id} 引用的 {size}px 图标不存在。")

            file_types = entry.get("fileTypes")
            if file_types is not None and not (
                isinstance(file_types, list) and all(isinstance(v, str) and v for v in file_types)
            ):
                self.add("high", "ui.file_types", path, f"入口 {entry_id} 的 fileTypes 应为非空字符串数组。")

    def _check_app_feature(self, path: Path, entry_id: str, feature: Any) -> None:
        if not isinstance(feature, dict):
            self.add("high", "ui.feature_type", path, f"入口 {entry_id} 的 feature 必须是对象。")
            return
        if "app" not in feature:
            return
        app = feature["app"]
        if not isinstance(app, dict):
            self.add("high", "ui.feature_app_type", path, f"入口 {entry_id} 的 feature.app 必须是对象。")
            return

        allowed_strings = {
            "navigationStyle": {"default", "custom"},
            "navigationBarTextStyle": {"auto", "black", "white"},
            "statusBarStyle": {"default", "hidden"},
            "pageOrientation": {"auto", "portrait", "landscape"},
            "desktopMode": {"auto", "true", "false"},
        }
        for field, allowed in allowed_strings.items():
            if field not in app:
                continue
            value = app[field]
            if field == "desktopMode" and isinstance(value, bool):
                continue
            if not isinstance(value, str) or value not in allowed:
                self.add("high", "ui.feature_app_value", path, f"入口 {entry_id} 的 feature.app.{field} 值非法。")
        if "hideCopyLink" in app and not isinstance(app["hideCopyLink"], bool):
            self.add("high", "ui.feature_app_value", path, f"入口 {entry_id} 的 feature.app.hideCopyLink 必须是布尔值。")
        for field in ("navigationBarBackgroundColor", "backgroundColor"):
            if field in app and not (
                isinstance(app[field], str) and re.fullmatch(r"auto|[0-9A-Fa-f]{6}", app[field])
            ):
                self.add("high", "ui.feature_app_color", path, f"入口 {entry_id} 的 feature.app.{field} 应为 auto 或无 # 的六位 RRGGBB。")

        self.add("info", "ui.feature_app_version", path, f"入口 {entry_id} 使用 feature.app；仅飞牛 App 1.36.0+ 生效，需验证旧 App/桌面 Web 回退。")

    def _check_lifecycle_scripts(self) -> None:
        cmd_dir = self.root / "cmd"
        if not cmd_dir.is_dir():
            return
        names = [
            "main", "install_init", "install_callback", "upgrade_init",
            "upgrade_callback", "uninstall_init", "uninstall_callback",
            "config_init", "config_callback",
        ]
        for name in names:
            path = cmd_dir / name
            if not path.is_file():
                continue
            try:
                mode = path.stat().st_mode
                if not mode & stat.S_IXUSR:
                    self.add("medium", "script.not_executable", path, "生命周期脚本未设置用户可执行位。")
            except OSError:
                pass

        main = cmd_dir / "main"
        text = self.text_files.get(main, "")
        if text:
            if "status" not in text:
                self.add("high", "main.status_missing", main, "cmd/main 未明显处理 status。")
            if not re.search(r"exit\s+3\b", text):
                self.add("medium", "main.status_code", main, "未发现 status 未运行时返回 3 的逻辑。")
            if "/var/apps/" in text:
                self.add("medium", "main.hardcoded_app_path", main, "cmd/main 硬编码 /var/apps 路径；应优先使用 TRIM_* 环境变量。")

    @staticmethod
    def _png_dimensions(path: Path) -> tuple[int, int] | None:
        try:
            with path.open("rb") as handle:
                header = handle.read(24)
        except OSError:
            return None
        if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", header[16:24])
        return None

    def _check_icons(self) -> None:
        expected = {"ICON.PNG": (64, 64), "ICON_256.PNG": (256, 256)}
        for name, dims in expected.items():
            path = self.root / name
            if not path.is_file():
                continue
            try:
                if path.stat().st_size > 1024 * 1024:
                    self.add("medium", "icon.too_large", path, "图标文件超过 1024 KB。")
            except OSError:
                pass
            actual = self._png_dimensions(path)
            if actual and actual != dims:
                self.add("medium", "icon.dimensions", path, f"PNG 尺寸为 {actual[0]}x{actual[1]}，期望 {dims[0]}x{dims[1]}。")

    def _all_text(self) -> str:
        return "\n".join(self.text_files.values())

    def _check_sdk_and_api_usage(self) -> None:
        all_text = self._all_text()
        manifest_path = self.root / "manifest"
        resource_path = self.root / "config" / "resource"
        scopes = set(self.resource.get("api-scope", [])) if isinstance(self.resource.get("api-scope", []), list) else set()

        uses_sdk = "@trimjs/web-app" in all_text or "new TrimApp" in all_text
        if uses_sdk and self.manifest.get("micro_app", "").lower() != "true":
            self.add("high", "sdk.micro_app", manifest_path, "检测到 TrimApp JS SDK，但 manifest 未声明 micro_app=true。")

        requirements = {
            "trim.file.sharedAccess": ["pickSharedFile", "authorizeSharedFile", "trim.file.getSharedAccessibleFolders", "trim.file.delSharedAccessibleFolder"],
            "trim.file.userAccess": ["pickUserFile", "authorizeUserFile", "trim.file.getUserAccessibleFolders", "trim.file.delUserAccessibleFolder"],
            "trim.file.userAcl": ["trim.file.checkUserACL"],
            "trim.file.path": ["trim.file.convertPath"],
            "trim.system.getPlatformConfig": ["trim.system.getPlatformConfig"],
        }
        for scope, markers in requirements.items():
            if any(marker in all_text for marker in markers) and scope not in scopes:
                self.add("high", "scope.missing_for_usage", resource_path, f"代码使用 {markers[0]} 等能力，但未声明 Scope {scope}。")

        if "openAppAuth" in all_text:
            if "parseAppAuthCallback" not in all_text:
                self.add("medium", "auth.callback_missing", self.root, "使用 openAppAuth，但未发现 parseAppAuthCallback 回调处理。")
            if "state" not in all_text:
                self.add("high", "auth.state_missing", self.root, "使用 openAppAuth，但未发现业务 state 生成/校验。")
            if "postMessage" in all_text and "event.origin" not in all_text:
                self.add("high", "auth.origin_check", self.root, "使用 postMessage 回传授权结果，但未发现 event.origin 校验。")

        if "$on('os/theme'" in all_text or '$on("os/theme"' in all_text or "$on('os/language'" in all_text or '$on("os/language"' in all_text:
            if "isStandaloneWeb" not in all_text or "isWeb" not in all_text:
                self.add("medium", "sdk.on_environment", self.root, "$on 事件监听应限制为 Web 宿主且非独立浏览器环境。")

    def _check_security_patterns(self) -> None:
        frontend_roots = [self.root / "app" / "ui", self.root / "app" / "www"]
        for path, text in self.text_files.items():
            normalized = text.lower()
            is_frontend = any(root == path or root in path.parents for root in frontend_roots)
            if is_frontend and ("trim_api_token" in normalized or "/api/v1/trimapp" in normalized):
                self.add("blocker", "token.frontend", path, "前端文件包含 TRIM_API_TOKEN 或后端 API 路径；后端 API 不得从浏览器调用。")

            if re.search(r"(?:echo|console\.log|print)\s*\(?[^\n]*TRIM_API_TOKEN", text, re.IGNORECASE):
                self.add("blocker", "token.logging", path, "发现可能把 TRIM_API_TOKEN 输出到日志或终端的代码。")

            if re.search(r"TRIM_API_TOKEN[^\n]*(?:>|>>|writeFile|write_text|database|insert)", text, re.IGNORECASE):
                self.add("blocker", "token.persistence", path, "发现可能持久化 TRIM_API_TOKEN 的代码。")

            if re.search(r"(?:req\.(?:query|body)|message)[^\n]{0,120}(?:uid|userid|isadmin)", normalized):
                self.add("high", "identity.client_controlled", path, "发现可能从客户端输入读取 UID/管理员标记；统一网关应用应使用 X-Trim-* Header。")

            if "child_process.exec(" in text or re.search(r"\bos\.system\s*\(", text):
                self.add("high", "command.shell_exec", path, "发现 shell 字符串执行；确认没有拼接用户输入，优先使用参数数组。")

            if path == self._ui_directory() / "index.cgi" or path == self.root / "app" / "index.cgi":
                self.add("high", "cgi.obsolete", path, "官方已移除 index.cgi 方案；静态页面和系统域名访问请迁移到统一网关。")

        gateway_sources = [text for text in self.text_files.values() if "X-Trim-" in text or "x-trim-" in text.lower()]
        if gateway_sources:
            combined = "\n".join(gateway_sources).lower()
            if "x-trim-userid" not in combined:
                self.add("medium", "gateway.uid_missing", self.root, "使用网关身份 Header，但未发现 X-Trim-Userid。")


def format_text(root: Path, issues: Iterable[Issue]) -> str:
    issues = list(issues)
    counts = {name: 0 for name in SEVERITY_RANK}
    for issue in issues:
        counts[issue.severity] += 1
    lines = [
        f"fnOS project heuristic validation: {root}",
        "NOTE: This does not replace fnpack build or testing on an fnOS device.",
        "",
    ]
    if not issues:
        lines.append("No issues found by this heuristic validator.")
        return "\n".join(lines)
    for issue in issues:
        lines.append(f"[{issue.severity.upper():7}] {issue.code} | {issue.path} | {issue.message}")
    lines.extend([
        "",
        "Summary: " + ", ".join(f"{k}={v}" for k, v in counts.items() if v),
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="fnOS application project directory")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args()

    validator = Validator(args.project)
    issues = validator.run()
    if args.json:
        payload = {
            "project": str(validator.root),
            "note": "Heuristic only; run fnpack build and test on an fnOS device.",
            "issues": [asdict(issue) for issue in issues],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_text(validator.root, issues))

    return 1 if any(issue.severity in {"blocker", "high"} for issue in issues) else 0


if __name__ == "__main__":
    sys.exit(main())
