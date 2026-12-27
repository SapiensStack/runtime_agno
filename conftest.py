"""
根级 conftest.py：把项目根目录加入 sys.path，让 sabio_client_sdk / startup 等本地包可以 import。
"""
import sys
import os

# 确保项目根目录在 sys.path 最前面
ROOT = os.path.dirname(__file__)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)