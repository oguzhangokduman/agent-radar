"""Konsolsuz baslatici (pythonw ile calistirin). Otomatik baslatma bunu kullanir."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from agent_radar.cli import main  # noqa: E402

main([])
