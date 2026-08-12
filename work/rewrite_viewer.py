# -*- coding: utf-8 -*-
import io
path = "web/templates/index.html"
with io.open(path, encoding="utf-8") as f:
    s = f.read()

start = "/* ---------- 3D viewer (offline WebGL"
end = "/* ---------- parse preview ---------- */"
i = s.find(start)
j = s.find(end)
assert i != -1 and j != -1 and i < j, (i, j)

new_viewer = u'''/* ---------- 3D viewer (offline WebGL, no external libs) ---------- */
var V3D_GL=null, V3D_PROG=null, V3D_BUF=null, V3D_N=0;
var V3D_SPH={az:0.7,el:0.3,r:1.0}, V3D_PAN={x:0,y:0}, V3D_CMAP=[], V3D_LEGEND=null;
var V3D_PITCH=1.26;

function _mkShader(gl,type,src){
  var sh=gl.createShader(type);
  gl.shaderSource(sh,src);
  gl.compileShader(sh);
  if(!gl.getShaderParameter(sh,gl.COMPILE_STATUS)){
    console.error("shader compile:", gl.getShaderInfoLog(sh));
  }
  return sh;
}

function initViewer(){
  if(V3D_GL){return V3D_GL;}
  var cv=document.createElement("canvas");
  cv.width=V3D.clientWidth||400;
  cv.height=380;
  V3D.innerHTML="";
  V3D.appendChild(cv);
  var gl=cv.getContext("webgl")||cv.getContext("experimental-webgl");
  if(!gl){
    V3D.innerHTML='<div class="v3d-empty" style="color:var(--err)">\u6d4f\u89c8\u5668\u4e0d\u652f\u6301WebGL</div>';
    return null;
  }
  V3D_GL=gl;
  gl.enable(gl.DEPTH_TEST);
  gl.clearColor(0.039,0.039,0.078,1.0);
  var vsSrc=[
    "attribute vec3 aPos;",
    "attribute vec3 aNorm;",
    "attribute vec3 aCol;",
    "uniform mat4 uMV;",
    "uniform mat4 uP;",
    "varying vec3 vCol;",
    "varying vec3 vNorm;",
    "void main(){",
    "  gl_Position=uP*uMV*vec4(aPos,1.0);",
    "  vCol=aCol;",
    "  vNorm=mat3(uMV)*aNorm;",
    "}"
  ].join("\\n");
  var fsSrc=[
    "precision mediump float;",
    "varying vec3 vCol;",
    "varying vec3 vNorm;",
    "void main(){",
    "  vec3 n=normalize(vNorm);",
    "  float d=max(dot(n,normalize(vec3(0.5,0.7,1.0))),0.0);",
    "  float amb=0.45;",
    "  gl_FragColor=vec4(vCol*(amb+0.55*d),1.0);",
    "}"
  ].join("\\n");
  var vs=_mkShader(gl,gl.VERTEX_SHADER,vsSrc);
  var fs=_mkShader(gl,gl.FRAGMENT_SHADER,fsSrc);
  var prog=gl.createProgram();
  gl.attachShader(prog,vs);
  gl.attachShader(prog,fs);
  gl.linkProgram(prog);
  if(!gl.getProgramParameter(prog,gl.LINK_STATUS)){
    console.error("program link:", gl.getProgramInfoLog(prog));
  }
  gl.useProgram(prog);
  V3D_PROG=prog;
  prog.aPos=gl.getAttribLocation(prog,"aPos");
  prog.aNorm=gl.getAttribLocation(prog,"aNorm");
  prog.aCol=gl.getAttribLocation(prog,"aCol");
  prog.uMV=gl.getUniformLocation(prog,"uMV");
  prog.uP=gl.getUniformLocation(prog,"uP");
  V3D_BUF=gl.createBuffer();
  setupViewerControls(cv);
  requestAnimationFrame(V3D_anim);
  return gl;
}

/* ---- matrix helpers (column-major, WebGL) ---- */
function _m4Persp(fovy,asp,near,far){
  var f=1.0/Math.tan(fovy/2.0);
  return [f/asp,0,0,0, 0,f,0,0, 0,0,(far+near)/(near-far),-1, 0,0,2*far*near/(near-far),0];
}
function _m4Mul(a,b){
  var o=new Array(16);
  for(var c=0;c<4;c++){
    for(var r=0;r<4;r++){
      o[c*4+r]=a[0*4+r]*b[c*4+0]+a[1*4+r]*b[c*4+1]+a[2*4+r]*b[c*4+2]+a[3*4+r]*b[c*4+3];
    }
  }
  return o;
}
function _m4Trans(x,y,z){return [1,0,0,0, 0,1,0,0, 0,0,1,0, x,y,z,1];}
function _m4RotX(a){var c=Math.cos(a),s=Math.sin(a);return [1,0,0,0, 0,c,s,0, 0,-s,c,0, 0,0,0,1];}
function _m4RotY(a){var c=Math.cos(a),s=Math.sin(a);return [c,0,-s,0, 0,1,0,0, s,0,c,0, 0,0,0,1];}

function V3D_anim(){
  var gl=V3D_GL;
  if(!gl){return;}
  gl.viewport(0,0,gl.canvas.width,gl.canvas.height);
  gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
  if(V3D_N>0){
    var asp=gl.canvas.width/gl.canvas.height;
    var p=_m4Persp(Math.PI/4.0,asp,0.1,50000.0);
    var dist=V3D_SPH.r*40.0;
    var mv=_m4Trans(V3D_PAN.x,V3D_PAN.y,-dist);
    mv=_m4Mul(mv,_m4RotX(V3D_SPH.el));
    mv=_m4Mul(mv,_m4RotY(V3D_SPH.az));
    gl.uniformMatrix4fv(V3D_PROG.uP,false,new Float32Array(p));
    gl.uniformMatrix4fv(V3D_PROG.uMV,false,new Float32Array(mv));
    gl.bindBuffer(gl.ARRAY_BUFFER,V3D_BUF);
    gl.enableVertexAttribArray(V3D_PROG.aPos);
    gl.vertexAttribPointer(V3D_PROG.aPos,3,gl.FLOAT,false,36,0);
    gl.enableVertexAttribArray(V3D_PROG.aNorm);
    gl.vertexAttribPointer(V3D_PROG.aNorm,3,gl.FLOAT,false,36,12);
    gl.enableVertexAttribArray(V3D_PROG.aCol);
    gl.vertexAttribPointer(V3D_PROG.aCol,3,gl.FLOAT,false,36,24);
    gl.drawArrays(gl.TRIANGLES,0,V3D_N);
  }
  requestAnimationFrame(V3D_anim);
}

function setupViewerControls(cv){
  var drag=false,mode="",sx=0,sy=0,lastDist=0;
  cv.addEventListener("mousedown",function(e){
    drag=true; mode=(e.button===2)?"pan":"rot"; sx=e.clientX; sy=e.clientY; e.preventDefault();
  });
  window.addEventListener("mouseup",function(){drag=false;});
  window.addEventListener("mousemove",function(e){
    if(!drag){return;}
    var dx=e.clientX-sx, dy=e.clientY-sy;
    if(mode==="rot"){
      V3D_SPH.az-=dx*0.01;
      V3D_SPH.el+=dy*0.01;
      if(V3D_SPH.el>1.5){V3D_SPH.el=1.5;}
      if(V3D_SPH.el<-1.5){V3D_SPH.el=-1.5;}
    }else{
      V3D_PAN.x+=dx*0.01;
      V3D_PAN.y-=dy*0.01;
    }
    sx=e.clientX; sy=e.clientY;
  });
  cv.addEventListener("contextmenu",function(e){e.preventDefault();});
  cv.addEventListener("wheel",function(e){
    e.preventDefault();
    var f=(e.deltaY>0)?1.15:0.87;
    V3D_SPH.r*=f;
    if(V3D_SPH.r<0.05){V3D_SPH.r=0.05;}
    if(V3D_SPH.r>50){V3D_SPH.r=50;}
  },{passive:false});
  cv.addEventListener("touchstart",function(e){
    if(e.touches.length===1){drag=true;mode="rot";sx=e.touches[0].clientX;sy=e.touches[0].clientY;}
    else if(e.touches.length===2){
      lastDist=Math.hypot(e.touches[0].clientX-e.touches[1].clientX, e.touches[0].clientY-e.touches[1].clientY);
    }
    e.preventDefault();
  },{passive:false});
  cv.addEventListener("touchmove",function(e){
    if(e.touches.length===1&&drag){
      var dx=e.touches[0].clientX-sx, dy=e.touches[0].clientY-sy;
      V3D_SPH.az-=dx*0.01; V3D_SPH.el+=dy*0.01;
      if(V3D_SPH.el>1.5){V3D_SPH.el=1.5;}
      if(V3D_SPH.el<-1.5){V3D_SPH.el=-1.5;}
      sx=e.touches[0].clientX; sy=e.touches[0].clientY;
    }else if(e.touches.length===2){
      var d=Math.hypot(e.touches[0].clientX-e.touches[1].clientX, e.touches[0].clientY-e.touches[1].clientY);
      if(lastDist>0){V3D_SPH.r*=lastDist/d;}
      if(V3D_SPH.r<0.05){V3D_SPH.r=0.05;}
      if(V3D_SPH.r>50){V3D_SPH.r=50;}
      lastDist=d;
    }
    e.preventDefault();
  },{passive:false});
  cv.addEventListener("touchend",function(){drag=false;lastDist=0;});
}

function _colorForRadius(r){
  for(var i=0;i<V3D_CMAP.length;i++){
    if(r<=V3D_CMAP[i].r_max+1e-6){return V3D_CMAP[i].color;}
  }
  if(V3D_CMAP.length){return V3D_CMAP[V3D_CMAP.length-1].color;}
  return [0.6,0.6,0.6];
}

function loadSTL(url,colorMap){
  if(colorMap&&colorMap.length){V3D_CMAP=colorMap;}
  var gl=initViewer();
  if(!gl){return;}
  if(V3D_LEGEND){V3D_LEGEND.remove();V3D_LEGEND=null;}
  V3DI.textContent="\u6b63\u5728\u52a0\u8f7dSTL...";
  fetch(url).then(function(resp){
    if(!resp.ok){throw new Error("HTTP "+resp.status);}
    return resp.arrayBuffer();
  }).then(function(buf){
    if(buf.byteLength<84){throw new Error("STL\u6587\u4ef6\u8fc7\u5c0f");}
    var dv=new DataView(buf);
    var nTri=dv.getUint32(80,true);
    var need=84+nTri*50;
    if(buf.byteLength<need){throw new Error("STL\u4e0d\u5b8c\u6574: \u9700"+need+"\u5b9e\u6709"+buf.byteLength);}
    /* pass 1: read all verts + bounding box */
    var verts=new Float32Array(nTri*9);
    var mn=[1e18,1e18,1e18], mx=[-1e18,-1e18,-1e18];
    var off=84;
    for(var t=0;t<nTri;t++){
      off+=12; /* skip normal */
      for(var k=0;k<3;k++){
        var vx=dv.getFloat32(off,true);
        var vy=dv.getFloat32(off+4,true);
        var vz=dv.getFloat32(off+8,true);
        off+=12;
        var base=t*9+k*3;
        verts[base]=vx; verts[base+1]=vy; verts[base+2]=vz;
        if(vx<mn[0]){mn[0]=vx;} if(vx>mx[0]){mx[0]=vx;}
        if(vy<mn[1]){mn[1]=vy;} if(vy>mx[1]){mx[1]=vy;}
        if(vz<mn[2]){mn[2]=vz;} if(vz>mx[2]){mx[2]=vz;}
      }
      off+=2; /* attribute count */
    }
    var ext=[mx[0]-mn[0],mx[1]-mn[1],mx[2]-mn[2]];
    var cx=(mn[0]+mx[0])/2, cy=(mn[1]+mx[1])/2, cz=(mn[2]+mx[2])/2;
    var maxExt=Math.max(ext[0],ext[1],ext[2]);
    if(maxExt<1e-9){maxExt=1;}
    var scl=8.0/maxExt;
    var pitch=V3D_PITCH||1.26;
    /* pass 2: build interleaved buffer pos(3)+norm(3)+col(3)=36B/vert */
    var fdata=new Float32Array(nTri*3*9);
    var fi=0;
    for(var t2=0;t2<nTri;t2++){
      var b0=t2*9, b1=b0+3, b2=b0+6;
      var v0x=verts[b0],v0y=verts[b0+1],v0z=verts[b0+2];
      var v1x=verts[b1],v1y=verts[b1+1],v1z=verts[b1+2];
      var v2x=verts[b2],v2y=verts[b2+1],v2z=verts[b2+2];
      /* face normal */
      var ax=v1x-v0x, ay=v1y-v0y, az=v1z-v0z;
      var bx2=v2x-v0x, by2=v2y-v0y, bz2=v2z-v0z;
      var nnx=ay*bz2-az*by2;
      var nny=az*bx2-ax*bz2;
      var nnz=ax*by2-ay*bx2;
      var nl=Math.hypot(nnx,nny,nnz);
      if(nl<1e-12){nl=1;}
      nnx/=nl; nny/=nl; nnz/=nl;
      /* centroid radius from nearest pin column (snap to pitch grid) */
      var cxC=(v0x+v1x+v2x)/3.0;
      var cyC=(v0y+v1y+v2y)/3.0;
      var gx=Math.round(cxC/pitch)*pitch;
      var gy=Math.round(cyC/pitch)*pitch;
      var rad=Math.hypot(cxC-gx, cyC-gy);
      var col=_colorForRadius(rad);
      fdata[fi++]=(v0x-cx)*scl; fdata[fi++]=(v0y-cy)*scl; fdata[fi++]=(v0z-cz)*scl;
      fdata[fi++]=nnx; fdata[fi++]=nny; fdata[fi++]=nnz;
      fdata[fi++]=col[0]; fdata[fi++]=col[1]; fdata[fi++]=col[2];
      fdata[fi++]=(v1x-cx)*scl; fdata[fi++]=(v1y-cy)*scl; fdata[fi++]=(v1z-cz)*scl;
      fdata[fi++]=nnx; fdata[fi++]=nny; fdata[fi++]=nnz;
      fdata[fi++]=col[0]; fdata[fi++]=col[1]; fdata[fi++]=col[2];
      fdata[fi++]=(v2x-cx)*scl; fdata[fi++]=(v2y-cy)*scl; fdata[fi++]=(v2z-cz)*scl;
      fdata[fi++]=nnx; fdata[fi++]=nny; fdata[fi++]=nnz;
      fdata[fi++]=col[0]; fdata[fi++]=col[1]; fdata[fi++]=col[2];
    }
    V3D_N=nTri*3;
    gl.bindBuffer(gl.ARRAY_BUFFER,V3D_BUF);
    gl.bufferData(gl.ARRAY_BUFFER,fdata,gl.STATIC_DRAW);
    V3D_SPH.r=1.0; V3D_PAN.x=0; V3D_PAN.y=0;
    /* legend */
    if(V3D_CMAP.length){
      V3D_LEGEND=document.createElement("div");
      V3D_LEGEND.setAttribute("style","position:absolute;top:8px;right:10px;background:rgba(10,10,20,0.85);border:1px solid #2e2e4a;border-radius:6px;padding:6px 8px;font-size:10.5px;z-index:2");
      var htm='<div style="color:#6ba8e0;font-weight:600;margin-bottom:3px">\u6750\u6599\u5206\u8272</div>';
      for(var li=0;li<V3D_CMAP.length;li++){
        var bd=V3D_CMAP[li];
        var cc="rgb("+Math.round(bd.color[0]*255)+","+Math.round(bd.color[1]*255)+","+Math.round(bd.color[2]*255)+")";
        htm+='<div style="display:flex;align-items:center;gap:5px;margin:2px 0"><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:'+cc+';border:1px solid #000"></span><span style="color:#e0e0e0">'+bd.label+'</span></div>';
      }
      V3D_LEGEND.innerHTML=htm;
      V3D.appendChild(V3D_LEGEND);
    }
    V3DI.textContent="\u5df2\u52a0\u8f7d \u00b7 "+nTri+" \u4e09\u89d2\u9762 \u00b7 \u5305\u56f4\u76d2 "+ext[0].toFixed(1)+"\u00d7"+ext[1].toFixed(1)+"\u00d7"+ext[2].toFixed(1)+" cm";
  }).catch(function(err){
    console.error("STL load failed:", err);
    V3DI.innerHTML='<span style="color:var(--err)">3D\u6a21\u578b\u52a0\u8f7d\u5931\u8d25: '+escapeHtml(String(err.message||err))+'</span>';
  });
}

$("v3dReset").addEventListener("click",function(){
  V3D_SPH={az:0.7,el:0.3,r:1.0};
  V3D_PAN={x:0,y:0};
});

/* ---------- OpenMC script download ---------- */
SCR.addEventListener("click",function(){
  if(!validateInput()){return;}
  SCR.disabled=true;
  var body={query:Q.value};
  var ov=collectOverrides();
  if(Object.keys(ov).length){body.overrides=ov;}
  fetch("/api/script",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})
   .then(function(r){return r.json();})
   .then(function(d){
     if(!d.ok){addLine("  \\u2717 \u811a\u672c\u751f\u6210\u5931\u8d25: "+(d.error||""),"err"); setHint(d.error||"\u811a\u672c\u751f\u6210\u5931\u8d25","err"); return;}
     addLine("  \\u2713 OpenMC\u811a\u672c\u5df2\u751f\u6210 ("+d.lines+"\u884c, "+d.size+"\u5b57\u8282)","ok");
     addLine("    \u542b: \u51e0\u4f55 + \u6750\u6599 + \u6e29\u5ea6 + \u5bc6\u5ea6 + settings\uff0c\u53ef\u76f4\u63a5 python "+d.filename+" \u8fd0\u884c","muted");
     var a=document.createElement("a"); a.href=d.url; a.download=d.filename; document.body.appendChild(a); a.click(); a.remove();
     setHint("OpenMC\u811a\u672c\u5df2\u4e0b\u8f7d","ok");
   })
   .catch(function(e){addLine("  \\u2717 \u7f51\u7edc\u9519\u8bef: "+e,"err");})
   .then(function(){SCR.disabled=false;});
});

'''

s = s[:i] + new_viewer + s[j:]

with io.open(path, "w", encoding="utf-8") as f:
    f.write(s)
print("OK viewer rewritten (clean); length", len(s))
