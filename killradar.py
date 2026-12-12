"""Gelistirme yardimcisi: yalnizca bu .venv'deki Agent Radar sureclerini kapatir."""
import os, psutil
root = os.path.dirname(os.path.abspath(__file__)).lower()
n = 0
for p in psutil.process_iter(["pid", "exe", "name"]):
    try:
        if p.pid != os.getpid() and (p.info["exe"] or "").lower().startswith(root) and p.info["name"].lower() == "pythonw.exe":
            for c in p.children(recursive=True):
                c.kill()
            p.kill(); n += 1
    except psutil.Error:
        pass
print("killed", n)
