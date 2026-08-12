# -*- coding: utf-8 -*-
PP = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\openmc-smart-simulator-完整学习包\04-级联推理管线\param_parser.py"
s = open(PP, encoding="utf-8").read()
old = ('    "pitch_cm": (0.0, 20.0, "栅距应大于0(单位cm)"),\n'
       '}\n\ndef validate(params):')
new = ('    "pitch_cm": (0.0, 20.0, "栅距应大于0(单位cm)"),\n'
       '    "height_cm": (1.0, 1000.0, "堆高应在1~1000cm之间"),\n'
       '}\n\ndef validate(params):')
assert old in s, "MOX bounds anchor not found"
assert s.count('"height_cm": (1.0, 1000.0') == 1, "expected exactly 1 height bound so far"
s = s.replace(old, new, 1)
open(PP, "w", encoding="utf-8").write(s)
print("MOX bounds fixed. height bound count:", s.count('"height_cm": (1.0, 1000.0'))
