"""
tools/code_review.py — 代码 Review 工具

提供基于 git 的代码 diff 提取能力，供 agent 在 code review 工作流中使用。

工具列表：
  - get_branch_diff: 获取开发分支与主分支之间的完整 diff 内容
"""
from __future__ import annotations

import logging
import os
import subprocess
from typing import Optional

from agno.tools import Toolkit

logger = logging.getLogger(__name__)


class CodeReviewTools(Toolkit):
    """代码 Review 工具集，提供 git 分支 diff 提取能力。"""

    def __init__(
        self,
        main_branch: str = "main",
        enable_get_branch_diff: bool = True,
        **kwargs,
    ):
        """初始化 CodeReviewTools。

        Args:
            main_branch: 主分支名称，默认为 main，也可设为 master 等。
            enable_get_branch_diff: 是否启用 get_branch_diff 工具。
        """
        self.main_branch = main_branch

        tools = []
        if enable_get_branch_diff:
            tools.append(self.get_branch_diff)

        super().__init__(name="code_review", tools=tools, **kwargs)

    def get_branch_diff(self, worktree_path: str, branch: str) -> str:
        """获取指定 git worktree 中开发分支与主分支之间的完整 diff 内容。

        对比开发分支相对于主分支的所有变更，输出标准 unified diff 格式，
        包含新增、修改、删除的文件内容。

        Args:
            worktree_path: git worktree 的本地绝对路径（由上游开发者提供）。
            branch: 需要 review 的开发分支名称。

        Returns:
            包含完整 diff 内容的字符串。如果没有变更则返回提示信息。
        """
        # Path safety check
        worktree_path = os.path.expanduser(worktree_path)
        if not os.path.isabs(worktree_path):
            return f"Error: worktree_path must be an absolute path, got: {worktree_path!r}"
        if not os.path.isdir(worktree_path):
            return f"Error: directory does not exist: {worktree_path!r}"

        # Verify it is a git repository
        try:
            result = subprocess.run(
                ["git", "-C", worktree_path, "rev-parse", "--git-dir"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode != 0:
                return f"Error: {worktree_path!r} is not a valid git repository"
        except subprocess.TimeoutExpired:
            return "Error: git command timed out"
        except FileNotFoundError:
            return "Error: git is not installed on this system"

        # Verify the target branch exists
        try:
            result = subprocess.run(
                ["git", "-C", worktree_path, "rev-parse", "--verify", branch],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode != 0:
                return f"Error: branch {branch!r} does not exist in repository {worktree_path!r}"
        except subprocess.TimeoutExpired:
            return "Error: git command timed out"

        # Verify the main branch exists
        try:
            result = subprocess.run(
                ["git", "-C", worktree_path, "rev-parse", "--verify", self.main_branch],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode != 0:
                return (
                    f"Error: main branch {self.main_branch!r} does not exist in repository {worktree_path!r}. "
                    f"If the main branch is not named '{self.main_branch}', please update the tool configuration."
                )
        except subprocess.TimeoutExpired:
            return "Error: git command timed out"

        # Run diff: three-dot comparison against merge-base, only changes unique to the feature branch
        # git diff <main>...<branch> == git diff $(git merge-base main branch) branch
        try:
            result = subprocess.run(
                [
                    "git", "-C", worktree_path,
                    "diff",
                    f"{self.main_branch}...{branch}",
                    "--stat",           # file change summary first
                    "--patch",          # then full diff patch
                ],
                capture_output=True,
                text=True,
                timeout=60,
                encoding="utf-8",
                errors="replace",
            )
        except subprocess.TimeoutExpired:
            return "Error: git diff timed out (exceeded 60s), the diff may be too large"

        if result.returncode != 0:
            error_msg = result.stderr.strip() if result.stderr else "unknown error"
            return f"Error: git diff failed: {error_msg}"

        diff_output = result.stdout.strip()
        if not diff_output:
            return (
                f"No differences found between branch {branch!r} and main branch {self.main_branch!r}, "
                f"or they point to the same commit."
            )

        # Build result header for agent context
        header = (
            f"# Git Diff Result\n"
            f"- Worktree: {worktree_path}\n"
            f"- Feature branch: {branch}\n"
            f"- Main branch: {self.main_branch}\n"
            f"- Comparison: {self.main_branch}...{branch} (three-dot diff, feature-branch-only changes)\n\n"
        )

        logger.info(
            f"[get_branch_diff] worktree={worktree_path!r} branch={branch!r} "
            f"main_branch={self.main_branch!r} diff_len={len(diff_output)}"
        )

        return header + diff_output