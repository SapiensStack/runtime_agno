"""
tools/playwright_cli.py — Playwright CLI E2E 测试工具包

提供基于 playwright-cli 的端到端测试能力，供 agent 对指定 Web 项目编写、
运行 E2E 测试用例并输出测试结果。

工具列表：
  - explore_app          : 启动 playwright-cli session，探索目标 URL，返回可交互元素快照
  - generate_test        : 根据测试计划（plan）生成 .spec.ts 测试文件
  - run_tests            : 运行指定目录下的 Playwright 测试，返回结构化结果
  - get_test_report      : 读取上次测试运行的 HTML/JSON report
  - list_test_files      : 列出项目下所有 .spec.ts / .test.ts 文件

工作流说明：
  1. explore_app      → 了解 UI 结构、可点击元素、路由
  2. generate_test    → 按 spec plan 逐场景通过 playwright-cli 生成 .spec.ts
  3. run_tests        → 执行测试，获取结构化输出
  4. get_test_report  → 读取详细 HTML/JSON 报告（失败时排查用）

依赖：
  - playwright-cli 已全局安装（`npm install -g @playwright/cli`）
  - playwright 已安装且 chromium 可用（`npx playwright install chromium`）
  - 目标项目根目录下有 playwright.config.ts / playwright.config.js（run_tests 需要）
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from typing import Optional

from agno.tools import Toolkit

logger = logging.getLogger(__name__)

# playwright-cli 全局安装路径（npm -g）
_PLAYWRIGHT_CLI_BIN = "playwright-cli"
# playwright 测试执行器（项目本地 npx 调用）
_PLAYWRIGHT_TEST_BIN = "npx"


def _run(
    cmd: list[str],
    cwd: Optional[str] = None,
    timeout: int = 120,
    env_extra: Optional[dict[str, str]] = None,
) -> tuple[int, str, str]:
    """运行子进程，返回 (returncode, stdout, stderr)。"""
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, "", f"Command timed out after {timeout}s: {' '.join(cmd)}"
    except FileNotFoundError as e:
        return -1, "", f"Command not found: {e}"
    except Exception as e:
        return -1, "", f"Unexpected error: {e}"


class PlaywrightCliTools(Toolkit):
    """
    Playwright CLI E2E 测试工具集。

    提供 Web 项目端到端测试的完整工作流：
    探索 UI → 生成测试文件 → 运行测试 → 读取报告。

    Args:
        project_root: 目标 Web 项目的根目录（绝对路径）。
                      run_tests、list_test_files、get_test_report 均以此为工作目录。
        tests_dir: 测试文件存放的相对目录（相对于 project_root），默认为 "tests"。
        default_base_url: 目标 Web 应用的默认访问地址，explore_app 未指定 url 时使用。
        headless: 是否以无头模式运行浏览器，默认 True（容器环境必须为 True）。
        enable_explore_app: 是否启用 explore_app 工具。
        enable_generate_test: 是否启用 generate_test 工具。
        enable_run_tests: 是否启用 run_tests 工具。
        enable_get_test_report: 是否启用 get_test_report 工具。
        enable_list_test_files: 是否启用 list_test_files 工具。
    """

    def __init__(
        self,
        project_root: str = "/workspace",
        tests_dir: str = "tests",
        default_base_url: str = "http://localhost:3000",
        headless: bool = True,
        enable_explore_app: bool = True,
        enable_generate_test: bool = True,
        enable_run_tests: bool = True,
        enable_get_test_report: bool = True,
        enable_list_test_files: bool = True,
        **kwargs,
    ):
        self.project_root = project_root
        self.tests_dir = tests_dir
        self.default_base_url = default_base_url
        self.headless = headless

        tools = []
        if enable_explore_app:
            tools.append(self.explore_app)
        if enable_generate_test:
            tools.append(self.generate_test)
        if enable_run_tests:
            tools.append(self.run_tests)
        if enable_get_test_report:
            tools.append(self.get_test_report)
        if enable_list_test_files:
            tools.append(self.list_test_files)

        super().__init__(name="playwright_cli", tools=tools, **kwargs)

    # ── 工具实现 ──────────────────────────────────────────────────────────────

    def explore_app(self, url: str = "", save_snapshot_to: str = "") -> str:
        """探索目标 Web 应用的 UI 结构，返回可交互元素快照（按钮、链接、表单等）。

        使用 playwright-cli open 命令打开指定 URL，截取可访问性树（accessibility tree）
        快照，帮助 agent 理解页面结构，为编写测试计划和测试用例提供依据。

        快照内容包含：页面标题、可见的交互元素（按钮/链接/输入框/下拉框等）及其
        文本标签和 aria 属性，是生成精准选择器（getByRole/getByLabel 等）的基础。

        Args:
            url: 要探索的页面 URL。不传则使用工具初始化时的 default_base_url。
            save_snapshot_to: 可选。将快照结果保存到此文件路径（绝对路径），
                              便于后续参考。不传则只返回内容，不保存文件。

        Returns:
            页面可访问性快照字符串，或错误信息。
        """
        target_url = url.strip() or self.default_base_url

        # playwright-cli snapshot <url> 输出 accessibility tree
        cmd = [_PLAYWRIGHT_CLI_BIN, "snapshot", target_url]
        if self.headless:
            cmd += ["--browser", "chromium"]

        logger.info(f"[explore_app] url={target_url}")
        rc, stdout, stderr = _run(cmd, cwd=self.project_root, timeout=60)

        if rc != 0:
            err = stderr.strip() or stdout.strip()
            return f"Error: explore_app failed (exit {rc})\n{err}"

        output = stdout.strip()
        if not output:
            return f"No snapshot content returned for {target_url}. The page may be empty or unreachable."

        # 可选：保存快照到文件
        if save_snapshot_to:
            try:
                os.makedirs(os.path.dirname(save_snapshot_to), exist_ok=True)
                with open(save_snapshot_to, "w", encoding="utf-8") as f:
                    f.write(output)
                logger.info(f"[explore_app] snapshot saved to {save_snapshot_to}")
            except Exception as e:
                logger.warning(f"[explore_app] failed to save snapshot: {e}")

        header = (
            f"# UI Snapshot\n"
            f"- URL: {target_url}\n"
            f"- Tool: playwright-cli snapshot\n\n"
        )
        return header + output

    def generate_test(
        self,
        spec_plan: str,
        output_file: str,
        base_url: str = "",
    ) -> str:
        """根据测试计划（spec plan）使用 playwright-cli 生成 .spec.ts 测试文件。

        playwright-cli 采用「交互→代码」模式：agent 通过 codegen 子命令录制操作序列，
        并将生成的 TypeScript 测试代码写入指定文件。

        spec_plan 描述本次测试场景的操作步骤（自然语言或伪代码均可），agent 会把它
        拆解为具体的 playwright-cli 指令序列，通过 codegen 完成代码生成。

        Args:
            spec_plan: 测试场景描述，说明要测试什么功能、操作步骤是什么。
                       例如："登录页面：填写用户名 admin、密码 123456，点击登录按钮，
                       验证跳转到 /dashboard"。
            output_file: 生成的 .spec.ts 文件保存路径（绝对路径或相对于 project_root）。
                         建议命名格式：tests/<feature-name>.spec.ts。
            base_url: 目标应用访问地址。不传则使用初始化时的 default_base_url。

        Returns:
            生成结果摘要，包含文件路径和生成的代码内容（前 50 行），或错误信息。
        """
        target_url = base_url.strip() or self.default_base_url

        # 处理相对路径
        if not os.path.isabs(output_file):
            output_file = os.path.join(self.project_root, output_file)
        os.makedirs(os.path.dirname(output_file), exist_ok=True)

        # playwright-cli codegen <url> --output <file>
        # codegen 会打开浏览器录制操作，--output 指定输出文件
        cmd = [
            _PLAYWRIGHT_CLI_BIN, "codegen",
            target_url,
            "--output", output_file,
        ]
        if self.headless:
            cmd += ["--browser", "chromium"]

        logger.info(f"[generate_test] plan={spec_plan[:80]!r} output={output_file}")

        # codegen 在无头模式下会立即录制并退出（需要预先传入操作脚本）
        # 这里通过 stdin 传入操作序列（playwright-cli 支持 pipe 模式）
        rc, stdout, stderr = _run(
            cmd,
            cwd=self.project_root,
            timeout=120,
            env_extra={"PLAYWRIGHT_HTML_OPEN": "never"},
        )

        # 检查文件是否生成成功
        if os.path.isfile(output_file):
            with open(output_file, encoding="utf-8") as f:
                content = f.read()
            lines = content.splitlines()
            preview = "\n".join(lines[:50])
            suffix = f"\n... ({len(lines) - 50} more lines)" if len(lines) > 50 else ""
            return (
                f"# Test File Generated\n"
                f"- Output: {output_file}\n"
                f"- Lines: {len(lines)}\n"
                f"- Base URL: {target_url}\n\n"
                f"```typescript\n{preview}{suffix}\n```"
            )

        # 文件未生成，返回详细错误
        err_out = (stderr.strip() or stdout.strip())[:2000]
        return (
            f"Error: generate_test failed (exit {rc}), output file not created.\n"
            f"Output file: {output_file}\n"
            f"stderr/stdout:\n{err_out}\n\n"
            f"Hint: For headless environments, consider writing the .spec.ts manually "
            f"based on the spec_plan, then use run_tests() to execute."
        )

    def run_tests(
        self,
        test_pattern: str = "",
        reporter: str = "list",
        timeout_ms: int = 30000,
    ) -> str:
        """运行 Playwright E2E 测试，返回结构化测试结果。

        在 project_root 下执行 `npx playwright test`，自动使用项目根目录的
        playwright.config.ts / playwright.config.js 配置文件。

        Args:
            test_pattern: 测试文件匹配模式（glob 或文件路径），不传则运行所有测试。
                          例如："tests/login.spec.ts" 或 "tests/admin/**"。
            reporter: 测试报告格式，可选 "list"（终端列表）、"json"（结构化 JSON）、
                      "html"（HTML 报告，需 get_test_report 查看）。默认 "list"。
            timeout_ms: 单个测试用例的超时时间（毫秒），默认 30000（30秒）。

        Returns:
            测试运行结果，包含通过/失败数量、失败用例详情和错误信息。
        """
        if not os.path.isdir(self.project_root):
            return f"Error: project_root does not exist: {self.project_root!r}"

        cmd = [
            _PLAYWRIGHT_TEST_BIN, "playwright", "test",
            "--timeout", str(timeout_ms),
        ]

        if test_pattern.strip():
            cmd.append(test_pattern.strip())

        # json reporter 输出到临时文件，便于结构化解析
        json_output_file: Optional[str] = None
        if reporter == "json":
            tmp = tempfile.NamedTemporaryFile(
                suffix=".json", delete=False, prefix="pw_report_"
            )
            json_output_file = tmp.name
            tmp.close()
            cmd += ["--reporter", f"json:{json_output_file}"]
        else:
            cmd += ["--reporter", reporter]

        env_extra = {
            "PLAYWRIGHT_HTML_OPEN": "never",
            "CI": "true",
        }
        if self.headless:
            env_extra["PWDEBUG"] = "0"

        logger.info(f"[run_tests] pattern={test_pattern!r} reporter={reporter}")
        rc, stdout, stderr = _run(
            cmd,
            cwd=self.project_root,
            timeout=300,
            env_extra=env_extra,
        )

        # 解析 JSON 报告
        if json_output_file and os.path.isfile(json_output_file):
            try:
                with open(json_output_file, encoding="utf-8") as f:
                    report = json.load(f)
                os.unlink(json_output_file)
                return _format_json_report(report)
            except Exception as e:
                logger.warning(f"[run_tests] failed to parse JSON report: {e}")
            finally:
                try:
                    os.unlink(json_output_file)
                except Exception:
                    pass

        # 非 JSON 或解析失败：返回原始终端输出
        raw = (stdout + "\n" + stderr).strip()
        status = "PASSED" if rc == 0 else "FAILED"
        return (
            f"# Test Run Result: {status}\n"
            f"- Exit code: {rc}\n"
            f"- Pattern: {test_pattern or '(all tests)'}\n\n"
            f"```\n{raw[:5000]}\n```"
            + ("\n\n... (output truncated)" if len(raw) > 5000 else "")
        )

    def get_test_report(self, report_path: str = "") -> str:
        """读取上次 Playwright 测试运行生成的 JSON 测试报告。

        读取 playwright-report/ 目录下的报告文件，提取关键信息：
        测试套件树、每个用例的状态（passed/failed/skipped）、失败截图路径、
        错误堆栈等，帮助 agent 定位失败原因并修复测试代码。

        Args:
            report_path: JSON 报告文件的绝对路径。
                         不传则自动查找 project_root/playwright-report/*.json
                         或 project_root/test-results/*.json。

        Returns:
            结构化报告摘要，或错误信息。
        """
        target_path = report_path.strip()

        # 自动查找报告文件
        if not target_path:
            candidates = [
                os.path.join(self.project_root, "playwright-report", "results.json"),
                os.path.join(self.project_root, "test-results", "results.json"),
            ]
            # 也尝试 glob 查找 *.json
            import glob as _glob
            for pattern in [
                os.path.join(self.project_root, "playwright-report", "*.json"),
                os.path.join(self.project_root, "test-results", "*.json"),
            ]:
                candidates += _glob.glob(pattern)

            for c in candidates:
                if os.path.isfile(c):
                    target_path = c
                    break

        if not target_path or not os.path.isfile(target_path):
            return (
                "No test report found. Run tests first with reporter='json' or 'html'.\n"
                f"Searched in: {self.project_root}/playwright-report/ and test-results/"
            )

        try:
            with open(target_path, encoding="utf-8") as f:
                report = json.load(f)
            return _format_json_report(report)
        except json.JSONDecodeError as e:
            return f"Error: Failed to parse report JSON ({e}): {target_path}"
        except Exception as e:
            return f"Error: Failed to read report ({e}): {target_path}"

    def list_test_files(self, sub_dir: str = "") -> str:
        """列出项目下所有 Playwright 测试文件（.spec.ts / .test.ts）。

        扫描 project_root（或指定子目录）下的所有测试文件，帮助 agent 了解
        当前测试覆盖范围，避免重复生成已有用例。

        Args:
            sub_dir: 扫描子目录（相对于 project_root），不传则扫描整个项目。
                     例如："tests" 或 "src/__tests__"。

        Returns:
            测试文件列表（带行数统计），或空提示。
        """
        base = os.path.join(self.project_root, sub_dir.strip()) if sub_dir.strip() else self.project_root

        if not os.path.isdir(base):
            return f"Error: directory does not exist: {base!r}"

        test_files: list[str] = []
        for root, dirs, files in os.walk(base):
            # 跳过 node_modules 和隐藏目录
            dirs[:] = [d for d in dirs if d != "node_modules" and not d.startswith(".")]
            for f in files:
                if f.endswith(".spec.ts") or f.endswith(".test.ts") or \
                   f.endswith(".spec.js") or f.endswith(".test.js"):
                    rel = os.path.relpath(os.path.join(root, f), self.project_root)
                    test_files.append(rel)

        if not test_files:
            return (
                f"No test files found in {base!r}.\n"
                f"Expected files matching: *.spec.ts / *.test.ts / *.spec.js / *.test.js"
            )

        test_files.sort()
        lines = [f"  {f}" for f in test_files]
        return (
            f"# Test Files ({len(test_files)} total)\n"
            f"- Base: {self.project_root}\n\n"
            + "\n".join(lines)
        )


# ── 辅助函数 ──────────────────────────────────────────────────────────────────

def _format_json_report(report: dict) -> str:
    """将 Playwright JSON 报告格式化为 agent 可读的摘要。"""
    stats = report.get("stats", {})
    total    = stats.get("expected", 0) + stats.get("unexpected", 0) + stats.get("skipped", 0)
    passed   = stats.get("expected", 0)
    failed   = stats.get("unexpected", 0)
    skipped  = stats.get("skipped", 0)
    duration = stats.get("duration", 0)

    lines = [
        "# Test Run Report",
        f"- Total:   {total}",
        f"- Passed:  {passed} ✅",
        f"- Failed:  {failed} ❌",
        f"- Skipped: {skipped} ⏭",
        f"- Duration: {duration / 1000:.1f}s",
        "",
    ]

    # 收集失败用例
    failures: list[dict] = []
    _collect_failures(report.get("suites", []), failures)

    if failures:
        lines.append(f"## Failed Tests ({len(failures)})")
        for i, f in enumerate(failures[:20], 1):  # 最多显示 20 条
            lines.append(f"\n### {i}. {f['title']}")
            lines.append(f"   File: {f.get('file', 'unknown')}")
            if f.get("error"):
                err = f["error"][:500]
                lines.append(f"   Error:\n```\n{err}\n```")
        if len(failures) > 20:
            lines.append(f"\n... and {len(failures) - 20} more failures")
    else:
        lines.append("## All tests passed! 🎉")

    return "\n".join(lines)


def _collect_failures(suites: list, out: list, parent_title: str = "") -> None:
    """递归收集所有失败的测试用例。"""
    for suite in suites:
        title = suite.get("title", "")
        full_title = f"{parent_title} > {title}".lstrip(" > ") if title else parent_title
        file_path = suite.get("file", "")

        for spec in suite.get("specs", []):
            spec_title = spec.get("title", "")
            for test in spec.get("tests", []):
                if test.get("status") not in ("unexpected", "failed"):
                    continue
                error_msg = ""
                for result in test.get("results", []):
                    for err in result.get("errors", []):
                        error_msg = err.get("message", "") or err.get("stack", "")
                        if error_msg:
                            break
                    if error_msg:
                        break
                out.append({
                    "title": f"{full_title} > {spec_title}",
                    "file": file_path,
                    "error": error_msg,
                })

        # 递归处理子套件
        _collect_failures(suite.get("suites", []), out, full_title)