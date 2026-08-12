# -*- coding: utf-8 -*-
import io, shutil, subprocess
# Extract just the loadSTL parse logic into a node-runnable form with DataView
viewer = io.open("web/templates/index.html", encoding="utf-8").read()
i = viewer.find("/* ---------- 3D viewer")
j = viewer.find("/* ---------- parse preview")
block = viewer[i:j]
# Build a node test harness that defines stubs + real DataView parse
test = '''// stub browser globals
var V3D={clientWidth:400, innerHTML:"", appendChild:function(){}};
var V3DI={textContent:"", innerHTML:""};
var V3D_GL=null, V3D_PROG=null, V3D_BUF=null, V3D_N=0;
var V3D_SPH={az:0.7,el:0.3,r:1.0}, V3D_PAN={x:0,y:0}, V3D_CMAP=[], V3D_LEGEND=null;
var V3D_PITCH=1.26;
function _colorForRadius(r){
  for(var i=0;i<V3D_CMAP.length;i++){if(r<=V3D_CMAP[i].r_max+1e-6){return V3D_CMAP[i].color;}}
  if(V3D_CMAP.length){return V3D_CMAP[V3D_CMAP.length-1].color;}
  return [0.6,0.6,0.6];
}
var fs=require("fs");
var buf=fs.readFileSync("model/7eb3a176b12c.stl");
var dv=new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
var nTri=dv.getUint32(80,true);
console.log("nTri:", nTri, "bufLen:", buf.byteLength, "need:", 84+nTri*50);
V3D_CMAP=[
  {label:"fuel",r_max:0.4096,color:[0.83,0.38,0.16]},
  {label:"clad",r_max:0.475,color:[0.44,0.44,0.44]},
  {label:"ctrl",r_max:0.4851,color:[0.97,0.51,0.09]},
  {label:"guide",r_max:0.495,color:[0.42,0.66,0.88]}
];
var verts=new Float32Array(nTri*9);
var mn=[1e18,1e18,1e18], mx=[-1e18,-1e18,-1e18];
var off=84;
for(var t=0;t<nTri;t++){
  off+=12;
  for(var k=0;k<3;k++){
    var vx=dv.getFloat32(off,true),vy=dv.getFloat32(off+4,true),vz=dv.getFloat32(off+8,true);
    off+=12;
    var base=t*9+k*3; verts[base]=vx;verts[base+1]=vy;verts[base+2]=vz;
    if(vx<mn[0])mn[0]=vx;if(vx>mx[0])mx[0]=vx;
    if(vy<mn[1])mn[1]=vy;if(vy>mx[1])mx[1]=vy;
    if(vz<mn[2])mn[2]=vz;if(vz>mx[2])mx[2]=vz;
  }
  off+=2;
}
console.log("bbox:", mn, "->", mx);
var ext=[mx[0]-mn[0],mx[1]-mn[1],mx[2]-mn[2]];
console.log("extents:", ext);
var cx=(mn[0]+mx[0])/2,cy=(mn[1]+mx[1])/2,cz=(mn[2]+mx[2])/2;
var maxExt=Math.max(ext[0],ext[1],ext[2]);
var scl=8.0/maxExt;
var counts={fuel:0,clad:0,ctrl:0,guide:0};
var fdata=new Float32Array(nTri*3*9);
var fi=0;
for(var t2=0;t2<nTri;t2++){
  var b0=t2*9,b1=b0+3,b2=b0+6;
  var v0x=verts[b0],v0y=verts[b0+1],v0z=verts[b0+2];
  var v1x=verts[b1],v1y=verts[b1+1],v1z=verts[b1+2];
  var v2x=verts[b2],v2y=verts[b2+1],v2z=verts[b2+2];
  var ax=v1x-v0x,ay=v1y-v0y,az=v1z-v0z;
  var bx2=v2x-v0x,by2=v2y-v0y,bz2=v2z-v0z;
  var nnx=ay*bz2-az*by2,nny=az*bx2-ax*bz2,nnz=ax*by2-ay*bx2;
  var nl=Math.hypot(nnx,nny,nnz); if(nl<1e-12){nl=1;}
  nnx/=nl;nny/=nl;nnz/=nl;
  var cxC=(v0x+v1x+v2x)/3.0,cyC=(v0y+v1y+v2y)/3.0;
  var gx=Math.round(cxC/1.26)*1.26,gy=Math.round(cyC/1.26)*1.26;
  var rad=Math.hypot(cxC-gx,cyC-gy);
  var col=_colorForRadius(rad);
  var lbl="other";
  for(var ci=0;ci<V3D_CMAP.length;ci++){if(rad<=V3D_CMAP[ci].r_max+1e-6){lbl=V3D_CMAP[ci].label;break;}}
  counts[lbl]=(counts[lbl]||0)+1;
  for(var kk=0;kk<3;kk++){
    var vxk=[v0x,v1x,v2x][kk],vyk=[v0y,v1y,v2y][kk],vzk=[v0z,v1z,v2z][kk];
    fdata[fi++]=(vxk-cx)*scl;fdata[fi++]=(vyk-cy)*scl;fdata[fi++]=(vzk-cz)*scl;
    fdata[fi++]=nnx;fdata[fi++]=nny;fdata[fi++]=nnz;
    fdata[fi++]=col[0];fdata[fi++]=col[1];fdata[fi++]=col[2];
  }
}
console.log("buffer floats:", fi, "expected:", nTri*3*9);
console.log("V3D_N:", nTri*3);
console.log("color counts:", counts);
console.log("scale:", scl, "center:", cx,cy,cz);
console.log("any NaN in fdata:", fdata.some(function(v){return isNaN(v);}));
console.log("PASS" if fi===nTri*3*9 && !fdata.some(function(v){return isNaN(v);}) else "FAIL");
'''
io.open("work/_stltest.js","w",encoding="utf-8").write(test)
node = shutil.which("node")
r = subprocess.run([node,"work/_stltest.js"], capture_output=True, text=True, timeout=20)
print("rc:", r.returncode)
print(r.stdout)
if r.stderr: print("STDERR:", r.stderr[:500])
