import io
p="work/_stltest.js"
lines=io.open(p,encoding="utf-8").read().splitlines()
# replace last line
lines[-1]='console.log(fi===nTri*3*9 && !fdata.some(function(v){return isNaN(v);}) ? "PASS" : "FAIL");'
io.open(p,"w",encoding="utf-8").write("\n".join(lines)+"\n")
print("fixed last line")
