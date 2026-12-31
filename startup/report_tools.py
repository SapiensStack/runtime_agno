"""
startup/report_tools.py — 容器启动时上报 agno 内置工具列表

镜像名和版本号从 pyproject.toml 自动读取（通过 config.TC_IMAGE_NAME / config.TC_IMAGE_TAG）。
agno 版本从 agno.__version__ 自动读取。

调用方式：
  await report_tools(http_client)

说明：
  - 上报失败不影响 agent 主流程，仅打印警告
  - 重复上报由服务端 UNIQUE KEY 静默忽略
  - TC_IMAGE_NAME / TC_IMAGE_TAG 为空时跳过上报并打印警告
"""
from __future__ import annotations

import importlib
import inspect
import logging
import os
import pkgutil
from typing import Any

logger = logging.getLogger("agno-agent.report_tools")


def _ast_scan_module(py_file: str, import_path: str) -> list[dict[str, Any]]:
    """AST 静态扫描单个 .py 文件，返回其中的 Toolkit 子类列表。

    不执行任何代码，用于 import 失败时的兑底扫描。
    因为不能运行，所以无法获取运行时动态注册的 function，返回的 functions 列表为空。
    """
    import ast as _ast
    TOOLKIT_BASENAMES = {"Toolkit"}
    result = []
    try:
        with open(py_file, encoding="utf-8") as f:
            tree = _ast.parse(f.read(), filename=py_file)
    except Exception:
        return result

    modname = os.path.splitext(os.path.basename(py_file))[0]
    for node in _ast.walk(tree):
        if not isinstance(node, _ast.ClassDef):
            continue
        bases = [
            b.id if isinstance(b, _ast.Name) else
            (b.attr if isinstance(b, _ast.Attribute) else None)
            for b in node.bases
        ]
        if not any(b in TOOLKIT_BASENAMES for b in bases if b):
            continue
        # 尝试从静态方法获取 function（如果有的话）
        functions: list[dict[str, str]] = []
        for item in node.body:
            if not isinstance(item, _ast.FunctionDef) or item.name.startswith("_"):
                continue
            doc = _ast.get_docstring(item)
            if not doc:
                continue
            functions.append({"name": item.name, "description": doc.splitlines()[0].strip()})
        result.append({
            "name":               node.name,
            "module":             import_path,
            "functions":          functions,  # 动态工具包可能为空
            "constructor_params": _ast_extract_init_params(node),  # AST 静态提取
        })
    return result


def _extract_missing_dep(err: Exception) -> str:
    """从 ImportError / ModuleNotFoundError 中提取缺失的包名。"""
    import re
    msg = str(err)

    # 最常见：ModuleNotFoundError: No module named 'xxx' 或 'xxx.yyy'
    m = re.search(r"No module named ['\"]([^'\"]+)['\"]", msg)
    if m:
        return m.group(1).split(".")[0]  # 取顶层包名

    # 常见：`xxx` not installed
    m = re.search(r"`([^`\s]+)`", msg)
    if m:
        pkg = m.group(1)
        # 过滤掉 pip install 命令片段
        if not pkg.startswith("pip"):
            return pkg

    # pip install xxx 格式，取第一个包名
    m = re.search(r"pip install ([\w\-]+)", msg)
    if m:
        return m.group(1)

    # 实实在在拿不到，取异常消息前 40 字符
    return msg[:40].strip()


def _normalize_type(type_str: str) -> tuple[str, list[str]]:
    """把 Python 类型字符串映射为前端友好的关键字枚举 + 选项列表。

    支持的枚举值（normalized_type）：
      - "enum"    — Literal[...] 类型，options 为备选字符串列表
      - "object"  — dict / Dict / Mapping 等字典/映射类型
      - "boolean" — bool / Optional[bool]
      - "list"    — list / List / Optional[list] 等列表类型
      - "number"  — int / float / Optional[int] 等数值类型
      - "string"  — str / Optional[str] / Union[Path, str] 等字符串类型
      - "unknown" — 无法识别的类型（兜底）

    不支持的类型（均映射为 unknown）：
      - bytes, bytearray
      - set, frozenset
      - tuple, Tuple
      - Callable, Coroutine, Awaitable
      - 自定义 class（非上述已知类型）
    """
    import re

    if not type_str:
        return ("unknown", [])

    s = type_str.strip()

    # 去掉 <class '...'> 包装
    if s.startswith("<class '") and s.endswith("'>"):
        s = s[8:-2]

    # ── 递归剥掉 typing.Optional[...] ─────────────────────────
    if s.startswith("typing.Optional["):
        inner = s[16:-1] if s.endswith("]") else s[16:]
        return _normalize_type(inner)

    # ── 递归剥掉 typing.Union[..., NoneType] ──────────────────
    if s.startswith("typing.Union["):
        inner = s[13:-1] if s.endswith("]") else s[13:]
        # 按逗号分割，注意 Union 中可能有嵌套[]，这里只做浅层分割
        parts = [p.strip() for p in inner.split(",")]
        non_none = [p for p in parts if p not in ("NoneType", "None")]
        if len(non_none) == 1:
            return _normalize_type(non_none[0])
        # 多类型 Union：按优先级取第一个能识别的（Literal 除外，Literal 优先处理）
        for p in non_none:
            if "Literal" in p:
                return _normalize_type(p)
        for p in non_none:
            nt, _ = _normalize_type(p)
            if nt != "unknown":
                return _normalize_type(p)
        return ("unknown", [])

    # ── Literal["x", "y"] → enum ───────────────────────────────
    literal_match = re.search(r'Literal\[(.*?)\]', s)
    if literal_match:
        inner = literal_match.group(1)
        # 提取引号内的字符串值（单引号或双引号）
        options = re.findall(r'["\']([^"\']+)["\']', inner)
        if options:
            return ("enum", options)

    # ── dict / Dict / Mapping → object ──────────────────────────
    lower = s.lower()
    if "dict" in lower or "mapping" in lower:
        return ("object", [])

    # ── bool → boolean ──────────────────────────────────────────
    if "bool" in lower:
        return ("boolean", [])

    # ── list → list ─────────────────────────────────────────────
    if "list" in lower:
        return ("list", [])

    # ── int / float → number ────────────────────────────────────
    if "int" in lower or "float" in lower:
        return ("number", [])

    # ── str → string（同时覆盖 Union[Path, str] 等含 str 的场景）
    if "str" in lower:
        return ("string", [])

    return ("unknown", [])


def _ast_extract_init_params(node: Any) -> list[dict[str, Any]]:
    """AST 静态提取 __init__ 参数名和简单注解（不含默认值和描述）。"""
    import ast as _ast
    params: list[dict[str, Any]] = []
    for item in node.body:
        if not isinstance(item, _ast.FunctionDef) or item.name != "__init__":
            continue
        # defaults 从后往前对应最后几个参数
        args = item.args.args
        defaults = item.args.defaults
        default_offset = len(args) - len(defaults)
        for i, arg in enumerate(args):
            if i == 0 and arg.arg == "self":
                continue
            has_default = i >= default_offset
            param_info: dict[str, Any] = {
                "name": arg.arg,
                "type": "unknown",
                "raw_type": "",
                "options": [],
                "default": None,
                "required": not has_default,
                "description": "",
            }
            if arg.annotation is not None:
                raw_type = ""
                if isinstance(arg.annotation, _ast.Name):
                    raw_type = arg.annotation.id
                elif isinstance(arg.annotation, _ast.Attribute):
                    val = arg.annotation.value
                    attr = arg.annotation.attr
                    if isinstance(val, _ast.Name):
                        raw_type = f"{val.id}.{attr}"
                    else:
                        raw_type = attr
                elif isinstance(arg.annotation, _ast.Subscript):
                    # 复杂子脚本类型，AST 无法精确还原，标记为 unknown
                    raw_type = ""
                normalized, opts = _normalize_type(raw_type)
                param_info["type"] = normalized
                param_info["raw_type"] = raw_type
                param_info["options"] = opts
            params.append(param_info)
        break  # 只取第一个 __init__
    return params


def _extract_constructor_params(cls) -> list[dict[str, Any]]:
    """扫描 Toolkit 子类 __init__，提取可配置参数。

    排除 self、*args、**kwargs。描述从 docstring Args: 段解析。
    返回值可直接 JSON 序列化。
    """
    import inspect
    import json

    params: list[dict[str, Any]] = []
    cls_name = cls.__name__

    try:
        sig = inspect.signature(cls.__init__)
    except (ValueError, TypeError):
        return params

    # 解析 __init__ docstring 的 Args: 段
    arg_docs: dict[str, str] = {}
    doc = inspect.getdoc(cls.__init__) or ""
    in_args = False
    for line in doc.split("\n"):
        stripped = line.strip()
        if stripped.lower().startswith("args:"):
            in_args = True
            continue
        if in_args:
            # 空行跳过
            if not stripped:
                continue
            # 遇到下一个大标题段则结束
            if stripped[0].isupper() and ":" in stripped[:20]:
                break
            if ":" in stripped:
                name_part, desc = stripped.split(":", 1)
                name_part = name_part.strip()
                # 去掉类型注解括号，如 "base_dir (Optional[Union[Path, str]])"
                if "(" in name_part and ")" in name_part:
                    name_part = name_part.split("(")[0].strip()
                arg_docs[name_part] = desc.strip()

    for name, param in sig.parameters.items():
        if name == "self":
            continue
        if param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue  # 跳过 *args / **kwargs

        type_str = "unknown"
        raw_type_str = ""
        options: list[str] = []
        if param.annotation is not inspect.Parameter.empty:
            raw_type_str = str(param.annotation)
            type_str, options = _normalize_type(raw_type_str)

        has_default = param.default is not inspect.Parameter.empty
        default_val = param.default if has_default else None

        # CodingTools 的 allowed_commands：取类属性 DEFAULT_ALLOWED_COMMANDS 作为默认值
        if cls_name == "CodingTools" and name == "allowed_commands":
            default_val = list(getattr(cls, "DEFAULT_ALLOWED_COMMANDS", []))

        # 默认值需可 JSON 序列化；Path/集合等转成字符串
        if default_val is not None:
            try:
                json.dumps(default_val)
            except (TypeError, ValueError):
                default_val = str(default_val)

        params.append({
            "name": name,
            "type": type_str,
            "raw_type": raw_type_str,
            "options": options,
            "default": default_val,
            "required": not has_default,
            "description": arg_docs.get(name, ""),
        })

    return params


def _scan_toolkits() -> list[dict[str, Any]]:
    """扫描本地 agno 安装，返回所有内置 toolkit 及其 function 列表。

    扫描范围：
      - 顶层 agno/tools/ + 其一级工具包（含 v3 的 file 和 knowledge）
      - 本项目 tools/ 目录（自定义扩展 toolkit）
    import 失败时 fallback AST 静态扫描，并记录 missing_deps。
    """
    import agno.tools
    from agno.tools.toolkit import Toolkit

    result: list[dict[str, Any]] = []
    seen_classes: set[str] = set()

    import logging as _logging
    _agno_logger = _logging.getLogger("agno")
    _orig_level  = _agno_logger.level
    _agno_logger.setLevel(_logging.CRITICAL)

    tools_path = agno.tools.__path__[0]

    scan_targets: list[tuple[str, str]] = [("agno.tools", tools_path)]
    for _, subdir, is_package in pkgutil.iter_modules([tools_path]):
        if not is_package:
            continue
        subpath = os.path.join(tools_path, subdir)
        if os.path.isdir(subpath):
            scan_targets.append((f"agno.tools.{subdir}", subpath))

    # 追加本项目自定义 toolkit 目录（相对于本文件的上级目录）
    _project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _custom_tools_path = os.path.join(_project_root, "tools")
    if os.path.isdir(_custom_tools_path):
        scan_targets.append(("tools", _custom_tools_path))

    try:
        for import_prefix, scan_path in scan_targets:
            for _, modname, ispkg in pkgutil.iter_modules([scan_path]):
                if ispkg:
                    continue

                full_import = f"{import_prefix}.{modname}"
                py_file     = os.path.join(scan_path, f"{modname}.py")
                missing_dep: str | None = None

                try:
                    mod = importlib.import_module(full_import)
                except (ImportError, ModuleNotFoundError) as e:
                    # fallback：AST 静态扫描
                    missing_dep = _extract_missing_dep(e)
                    logger.debug(f"[AST fallback] {full_import} 缺失依赖 {missing_dep!r}，改用静态扫描")
                    for entry in _ast_scan_module(py_file, full_import):
                        if entry["name"] in seen_classes:
                            continue
                        seen_classes.add(entry["name"])
                        entry["missing_deps"] = [missing_dep]
                        result.append(entry)
                    continue
                except Exception as e:
                    logger.debug(f"跳过模块 {full_import}：{e}")
                    continue

                for cls_name, cls in inspect.getmembers(mod, inspect.isclass):
                    if (
                        cls is Toolkit
                        or not issubclass(cls, Toolkit)
                        or cls.__module__ != mod.__name__
                        or cls_name in seen_classes
                    ):
                        continue

                    seen_classes.add(cls_name)

                    functions: list[dict[str, str]] = []
                    for fn_name, fn_obj in cls.__dict__.items():
                        # check_escape 是内部路径检查，公开方法反射会将它误报为工具。
                        if cls_name == "LocalFileSystemTools" and fn_name == "check_escape":
                            continue
                        if fn_name.startswith("_") or not callable(fn_obj):
                            continue
                        doc = inspect.getdoc(fn_obj)
                        if not doc:
                            continue
                        functions.append({"name": fn_name, "description": doc.splitlines()[0].strip()})

                    # functions 为空也上报（如 MCPTools 动态注册类）
                    # missing_deps 为空表示 import 成功，依赖齐全
                    result.append({
                        "name":               cls_name,
                        "module":             full_import,
                        "functions":          functions,
                        "missing_deps":       [],
                        "constructor_params": _extract_constructor_params(cls),
                    })
    finally:
        _agno_logger.setLevel(_orig_level)

    return result


async def report_tools(http_client: Any) -> None:
    """
    扫描本地 agno 工具并上报到 teamchat server。

    Parameters
    ----------
    http_client : sabio_client_sdk.rest.HttpClient
        已通过 set_api_token() 配置好认证的 HTTP 客户端实例。
    """
    import agno
    import config

    image_name = config.TC_IMAGE_NAME
    image_tag  = config.TC_IMAGE_TAG

    if not image_name or not image_tag:
        logger.warning(
            "TC_IMAGE_NAME 或 TC_IMAGE_TAG 为空（pyproject.toml 读取失败？），跳过工具列表上报。"
        )
        return

    agno_version = agno.__version__
    logger.info(f"开始扫描 agno 工具列表（agno={agno_version}, image={image_name}:{image_tag}）...")

    try:
        toolkits = _scan_toolkits()
    except Exception as e:
        logger.warning(f"扫描 agno 工具列表失败，跳过上报：{e}")
        return

    logger.info(f"扫描完成，共 {len(toolkits)} 个 toolkit，准备上报...")

    try:
        await http_client.post(
            "/api/agent-tools/report",
            {
                "image_name":   image_name,
                "image_tag":    image_tag,
                "agno_version": agno_version,
                "toolkits":     toolkits,
            },
        )
        fn_count = sum(len(tk["functions"]) for tk in toolkits)
        logger.info(f"工具列表上报成功：{len(toolkits)} 个 toolkit，{fn_count} 个 function")
    except Exception as e:
        if "RUNTIME_MISMATCH" in str(e) or "RUNTIME_VERSION_MISMATCH" in str(e):
            raise RuntimeError(
                "Sabio 运行时类型或版本不匹配，启动终止"
            ) from e
        logger.warning(f"工具列表上报失败（不影响主流程）：{e}", exc_info=True)
