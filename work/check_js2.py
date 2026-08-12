# -*- coding: utf-8 -*-
import sys, re, io, shutil, subprocess
sys.path.insert(0,"src"); sys.path.insert(0,"web")
import web_app
html = web_app.app.test_client().get("/").get_data(as_text=True)
m = re.search(r"<script>(.*?)</script>", html, re.S)
js = m.group(1)
io.open("work/_full.js","w",encoding="utf-8").write(js)
node = shutil.which("node")
if node:
    r = subprocess.run([node,"--check","work/_full.js"], capture_output=True, text=True, timeout=15)
    print("node --check rc:", r.returncode)
    if r.stderr: print("STDERR:", r.stderr[:800])
    if r.stdout: print("STDOUT:", r.stdout[:300])
else:
    print("node not found")
