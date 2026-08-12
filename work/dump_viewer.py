import io
s = io.open("web/templates/index.html", encoding="utf-8").read()
i = s.find("/* ---------- 3D viewer (offline WebGL")
j = s.find("/* ---------- parse preview")
block = s[i:j]
lines = block.splitlines()
for idx, ln in enumerate(lines, 1):
    print("%3d  %s" % (idx, ln))
