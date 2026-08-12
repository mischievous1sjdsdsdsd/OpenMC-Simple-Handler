
"use strict";
const $=function(id){return document.getElementById(id);};
var Q=$("query"), RUN=$("runBtn"), PARSE=$("parseBtn"), HINT=$("hint"),
    CON=$("console"), RB=$("resultBox"), IB=$("imgBox"), STATUS=$("status"),
    CAD=$("cadBtn"), CDB=$("cadBox"),
    SCR=$("scriptBtn"), V3D=$("viewer3d"), V3DI=$("v3dInfo");

/* ---------- PWR benchmark presets (inputs 1/2/3) ---------- */
var PWR_CASES=[
 {label:"基准1 UO2栅元", q:"二氧化铀燃料棒正方形栅格,置于轻水慢化剂中。燃料富集度4.5%,UO2芯块,锆-4合金包壳。栅距1.26 cm。无反射层。系统温度600 K。棒外径0.95 cm,包壳厚度0.057 cm,芯块直径0.819 cm,活性段高度200 cm。慢化剂轻水密度0.66 g/cm3。所有材料温度均为600 K。k_eff=1.0临界基准。"},
 {label:"基准2 17×17组件", q:"17×17正方形栅格的二氧化铀燃料棒组件,浸没于轻水慢化剂/冷却剂中,外侧为轻水反射层。燃料富集度4.5 wt% U-235,UO2芯块装于锆-4合金包壳管内。栅距1.26 cm。组件含264根燃料棒、24根导向管(充轻水)、1根中心测量管。棒外径0.95 cm,包壳厚度0.057 cm,芯块直径0.819 cm,活性燃料高度365.76 cm。导向管内径1.072 cm,壁厚0.041 cm。慢化剂为含硼轻水,硼浓度0 ppm,密度0.66 g/cm3。轻水反射层在组件四周及上下,厚度≥20 cm。系统温度600 K,压力15.5 MPa。临界基准,k_eff=1.0。"},
 {label:"基准3 Gd+控制棒", q:"压水堆17×17正方形燃料组件临界基准实验模型。燃料为UO2,富集度4.5 wt% U-235,含234U 0.04 wt%、235U 4.5 wt%、238U 95.46 wt%;芯块密度10.30 g/cm3,理论密度95%,氧按化学计量。芯块直径0.819 cm,装于锆-4合金包壳管(外径0.95 cm,壁厚0.057 cm,密度6.55 g/cm3)内,活性燃料高度365.76 cm。栅距1.26 cm,正方形排列;组件含264根燃料棒、24根导向管、1根中心测量管。其中16根为可燃毒物棒,Gd2O3含量8 wt%(与UO2混合,Gd以天然同位素组成),富集度仍为4.5%;8根导向管内插入Ag-In-Cd(80-15-5 wt%)控制棒,包壳为不锈钢,其余导向管充轻水。中心测量管空置。慢化剂兼冷却剂为含硼轻水,硼浓度1000 ppm,密度0.66 g/cm3。组件四周及上下均设轻水反射层,厚度30 cm。所有材料温度均匀为600 K,系统压力15.5 MPa。燃料棒栅格无格架(简化)。临界条件k_eff=1.00,不确定度<0.3%。"}
];
(function(){
 var pwrRow=$("pwrRow");
 PWR_CASES.forEach(function(c){
  var b=document.createElement("button"); b.textContent=c.label;
  b.onclick=function(){ resetForm(); Q.value=c.q; setHint("",""); Q.focus(); };
  pwrRow.appendChild(b);
 });
})();

/* ---------- Hcf003 case presets ---------- */
var HCF_COMMON={fuel:"UO2",enrichment:0.9,clad_material:"SS304",geometry_type:"lattice",
 lattice_type:"hex",n_pins:19,r_fuel_cm:3.80,r_clad_in_cm:3.85,r_clad_out_cm:4.15,
 temp_K:291,height_cm:37,fuel_density:10.0};
var CASES={
 "Case1":{label:"Case1 8.32cm H2O 侧反射",pitch:8.32,mod:"H2O",d2o:"",refmat:"H2O",refsides:"side,bottom"},
 "Case2":{label:"Case2 8.32cm D2O 侧反射",pitch:8.32,mod:"mixed",d2o:0.8893,refmat:"H2O",refsides:"side,bottom"},
 "Case5":{label:"Case5 9.32cm H2O 裸壁",pitch:9.32,mod:"H2O",d2o:"",refmat:"H2O",refsides:"bottom"},
 "Case6":{label:"Case6 11.33cm D2O 裸壁",pitch:11.33,mod:"mixed",d2o:0.8893,refmat:"H2O",refsides:"bottom"},
 "Case8":{label:"Case8 11.33cm H2O 裸壁",pitch:11.33,mod:"H2O",d2o:"",refmat:"H2O",refsides:"bottom"},
 "Case10":{label:"Case10 11.33cm 混合 侧反射",pitch:11.33,mod:"mixed",d2o:0.65,refmat:"H2O",refsides:"side,bottom"}
};
(function(){
 var caseRow=$("caseRow");
 Object.keys(CASES).forEach(function(k){
  var b=document.createElement("button"); b.className="bench"; b.textContent=CASES[k].label;
  b.onclick=function(){ loadCase(k); };
  caseRow.appendChild(b);
 });
})();
function loadCase(k){
 var c=CASES[k];
 setField("f_fuel",HCF_COMMON.fuel); setField("f_enrichment",HCF_COMMON.enrichment);
 setField("f_moderator",c.mod); setField("f_d2o",c.d2o);
 setField("f_clad",HCF_COMMON.clad_material); setField("f_geom",HCF_COMMON.geometry_type);
 setField("f_lat",HCF_COMMON.lattice_type); setField("f_npins",HCF_COMMON.n_pins);
 setField("f_pitch",c.pitch); setField("f_temp",HCF_COMMON.temp_K);
 setField("f_rfuel",HCF_COMMON.r_fuel_cm); setField("f_rcladin",HCF_COMMON.r_clad_in_cm);
 setField("f_rcladout",HCF_COMMON.r_clad_out_cm); setField("f_height",HCF_COMMON.height_cm);
 setField("f_refmat",c.refmat); setField("f_refthick",30); setField("f_refsides",c.refsides);
 setField("f_rho",HCF_COMMON.fuel_density);
 $("advPanel").open=true;
 setHint("已载入 "+c.label+" 参数，点运行仿真走VM（基准 k_eff≈1.00）","ok");
}
function setField(id,val){
 var e=$(id);
 if(val===""||val===undefined){if(e.tagName==="SELECT"){e.selectedIndex=0;}else{e.value="";}}
 else{e.value=val;}
}
function resetForm(){
 /* clear stale advanced-panel state (e.g. Hcf003 hex preset) so it
    cannot contaminate a PWR square-assembly run via collectOverrides */
 ["f_fuel","f_enrichment","f_moderator","f_d2o","f_clad","f_geom","f_lat",
  "f_npins","f_pitch","f_temp","f_rfuel","f_rcladin","f_rcladout","f_height",
  "f_refmat","f_refthick","f_refsides","f_rho","f_td","f_cladrho","f_modrho",
  "f_latsize","f_nguide","f_gtin","f_gtout","f_ninstr","f_ncr","f_crmat",
  "f_nbp","f_gd","f_boron","f_press"].forEach(function(id){setField(id,"");});
}

/* ---------- mode switch ---------- */
$("modeNL").onclick=function(){
 $("modeNL").classList.add("on"); $("modeBench").classList.remove("on");
 $("nlBox").style.display=""; $("benchBox").style.display="none";
 $("modeTag").textContent="自然语言";
 resetForm();
};
$("modeBench").onclick=function(){
 $("modeBench").classList.add("on"); $("modeNL").classList.remove("on");
 $("nlBox").style.display="none"; $("benchBox").style.display="";
 $("modeTag").textContent="基准题";
 loadCase("Case1");
};

/* ---------- collect overrides from advanced panel ---------- */
function collectOverrides(){
 var o={};
 var get=function(id){var e=$(id);return e?e.value.trim():"";};
 function trySet(fid,key){var v=get(fid); if(v!==""){o[key]=v;}}
 trySet("f_fuel","fuel");trySet("f_enrichment","enrichment");trySet("f_moderator","moderator");
 trySet("f_d2o","d2o_fraction");trySet("f_clad","clad_material");trySet("f_geom","geometry_type");
 trySet("f_lat","lattice_type");trySet("f_npins","n_pins");trySet("f_pitch","pitch_cm");
 trySet("f_temp","temp_K");trySet("f_rfuel","r_fuel_cm");trySet("f_rcladin","r_clad_in_cm");
 trySet("f_rcladout","r_clad_out_cm");trySet("f_height","height_cm");trySet("f_refmat","reflector_material");
 trySet("f_refthick","reflector_thickness_cm");trySet("f_refsides","reflector_sides");trySet("f_rho","fuel_density");
 trySet("f_td","fuel_td_pct");trySet("f_cladrho","clad_density");trySet("f_modrho","moderator_density_explicit");
 trySet("f_latsize","lattice_size");trySet("f_nguide","n_guide_tubes");trySet("f_gtin","guide_tube_inner_cm");trySet("f_gtout","guide_tube_outer_cm");
 trySet("f_ninstr","n_measurement_tubes");trySet("f_ncr","n_control_rods");trySet("f_crmat","control_rod_material");
 trySet("f_nbp","n_burnable_poison");trySet("f_gd","gd2o3_wt_pct");trySet("f_boron","boron_ppm");trySet("f_press","pressure_MPa");
 return o;
}

/* ---------- validation + hints ---------- */
function validateInput(){
 var q=Q.value.trim();
 if(!q && Object.keys(collectOverrides()).length===0){ setHint("输入不能为空","err"); return false; }
 if(q.length>2000){ setHint("输入过长（上限2000字符）","err"); return false; }
 setHint("",""); return true;
}
function setHint(msg,type){ HINT.textContent=msg; HINT.className="hint"+(type?" "+type:""); }
Q.addEventListener("input",function(){setHint("","");});

document.querySelectorAll("#nlBox .row button").forEach(function(b){
 b.addEventListener("click",function(){ Q.value=b.dataset.q; setHint("",""); Q.focus(); });
});

/* ---------- console helpers ---------- */
function clearConsole(){ CON.innerHTML=""; }
function addLine(text,cls){
 var d=document.createElement("div"); d.className="ln"+(cls?(" "+cls):"");
 d.textContent=text; CON.appendChild(d); CON.scrollTop=CON.scrollHeight;
}
function setStatus(t){ STATUS.innerHTML=t; }
function showImage(url,caption){
 IB.innerHTML='<div><img src="'+url+"?t="+Date.now()+'" alt="构型截面图"><div class="img-meta">'+escapeHtml(caption)+'</div></div>';
}
function escapeHtml(s){
 s=String(s);
 return s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}

/* ---------- parameter table ---------- */
var PARAM_GROUPS=[
 {title:"燃料与材料",keys:[["fuel","燃料"],["enrichment","富集度"],["pu_grade","Pu品位"],
  ["u_isotopics","U同位素(wt%)"],["fuel_density","燃料密度(g/cm³)"],["fuel_td_pct","理论密度(%TD)"],
  ["clad_material","包壳材料"],["clad_density","包壳密度(g/cm³)"]]},
 {title:"几何与栅格",keys:[["geometry_type","几何类型"],["lattice_type","栅格类型"],["lattice_size","栅格规模"],
  ["n_pins","燃料棒数"],["pitch_cm","栅距(cm)"],["r_fuel_cm","燃料芯块半径(cm)"],
  ["r_clad_in_cm","包壳内半径(cm)"],["r_clad_out_cm","包壳外半径(cm)"],
  ["height_cm","活性高度(cm)"],["radius_cm","堆芯半径(cm)"]]},
 {title:"组件内部",keys:[["n_guide_tubes","导向管数"],["guide_tube_inner_cm","导向管内半径(cm)"],
  ["guide_tube_outer_cm","导向管外半径(cm)"],["n_measurement_tubes","测量管数"],
  ["n_control_rods","控制棒数"],["control_rod_material","控制棒材料"],
  ["n_burnable_poison","可燃毒物棒数"],["gd2o3_wt_pct","Gd2O3(wt%)"]]},
 {title:"慢化剂与反射层",keys:[["moderator","慢化剂"],["d2o_fraction","D2O份额"],
  ["moderator_density","慢化剂密度(g/cm³)"],["moderator_density_explicit","显式慢化剂密度(g/cm³)"],
  ["water_density","水密度(g/cm³)"],["boron_ppm","硼浓度(ppm)"],
  ["reflector_material","反射层材料"],["reflector_thickness_cm","反射层厚度(cm)"],["reflector_sides","反射层方位"]]},
 {title:"运行条件",keys:[["temp_K","温度(K)"],["pressure_MPa","压力(MPa)"],["target","计算目标"],
  ["burnup_GWd_t","燃耗(GWd/t)"],["specific_power_W_kgHM","比功率(W/kgHM)"]]}
];
function fmtParam(k,v){
 if(v==null||v===""||(Array.isArray(v)&&v.length===0)){return null;}
 if(k==="enrichment"){return (v*100).toFixed(2)+"%";}
 if(k==="u_isotopics"){
  var o=v||{};return Object.keys(o).sort().map(function(iso){return iso.toUpperCase()+"="+o[iso]+"wt%";}).join(" ");
 }
 if(k==="reflector_sides"){
  return (v||[]).map(function(s){var m={side:"侧向",bottom:"底部",top:"顶部"};return m[s]||s;}).join("/");
 }
 if(typeof v==="number"){return String(v);}
 if(typeof v==="object"){return JSON.stringify(v);}
 return String(v);
}
function paramsTable(p){
 if(!p||typeof p!=="object"){return "";}
 var html="",cnt=0;
 PARAM_GROUPS.forEach(function(g){
  var rows="";
  g.keys.forEach(function(pair){
   var k=pair[0],label=pair[1];
   var v=fmtParam(k,p[k]);
   if(v!=null){cnt++;rows+='<div class="prow"><span class="plabel">'+label+'</span><span class="pval">'+escapeHtml(v)+'</span></div>';}
  });
  if(rows){html+='<div class="pgroup"><div class="pgtitle">'+g.title+'</div><div class="pgrid">'+rows+'</div></div>';}
 });
 if(!html){return "";}
 return '<details class="ptable" open><summary>解析参数详情（'+cnt+'项）</summary>'+html+'</details>';
}

/* ---------- analysis text formatter (safe, no broken regex) ---------- */
function fmtAnalysis(t){
 if(!t){return "";}
 var safe=escapeHtml(t);
 /* Split on 【 to create section headers; split on 。 for line breaks */
 var parts=safe.split("【");
 var out=[];
 parts.forEach(function(part,idx){
  if(part===""){return;}
  /* restore the 【 for non-first sections, mark as section header */
  var isSec=(idx>0);
  var content=(isSec?"【":"")+part;
  /* split sentences on 。 (keep the period) */
  var sentences=content.split("。");
  sentences.forEach(function(s,i){
   var line=s+((i<sentences.length-1)?"。":"");
   line=line.trim();
   if(!line){return;}
   if(isSec && i===0){
    out.push('<span class="asec">'+line+'</span>');
   }else{
    out.push('<span style="display:block">'+line+'</span>');
   }
  });
 });
 return out.join("");
}

/* ---------- result rendering ---------- */
function showResult(d){
 var ptable=paramsTable(d.params);
 if(d.k_eff==null){
  RB.innerHTML='<div class="result-empty">未能获得 k-eff（执行失败或VM未连接，见控制台）</div>'+ptable;
  return;
 }
 var stepsHtml="";
 (d.steps||[]).forEach(function(s){
  var x="";
  if(s.k_eff){x=" → k="+s.k_eff;}
  if(s.case_id){x=" → "+s.case_id;}
  stepsHtml+='<div class="s"><b>['+escapeHtml(s.step||"")+']</b> '+escapeHtml(s.method||"")+' ('+escapeHtml(s.confidence||s.status||"")+')'+escapeHtml(x)+'</div>';
 });
 var keff=d.k_eff, kstd=d.k_std||0;
 RB.innerHTML='<div class="kcard"><div class="krow">'
   +'<div><div class="klabel">k-eff</div><div class="kval">'+keff.toFixed(6)+'</div></div>'
   +'<div style="text-align:right"><div class="klabel">± σ</div><div class="kval sub">'+kstd.toFixed(6)+'</div></div></div>'
   +'<div style="margin-top:8px"><span class="klabel">数据来源</span><span class="ksrc">'+escapeHtml(d.source||"未知")+'</span></div></div>'
   +ptable
   +'<div class="analysis">'+fmtAnalysis(d.analysis)+'</div><div class="steps">'+stepsHtml+'</div>';
}

/* ---------- engineering CAD export (STL/SCAD/DXF) ---------- */
CAD.addEventListener("click",function(){
 if(!validateInput()){return;}
 CAD.disabled=true;
 CDB.innerHTML='<div class="img-empty"><span class="spin"></span> 正在生成工程CAD（STL/SCAD/DXF）...</div>';
 var body={query:Q.value};
 var ov=collectOverrides(); if(Object.keys(ov).length){body.overrides=ov;}
 fetch("/api/cad",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})
  .then(function(r){return r.json();})
  .then(function(d){
   if(!d.ok){CDB.innerHTML='<div class="img-empty" style="color:var(--err)">'+escapeHtml(d.error||"CAD生成失败")+'</div>'; return;}
   var meta=[];
   if(d.geometry_type){meta.push(d.geometry_type);}
   if(d.lattice_type){meta.push(d.lattice_type);}
   if(d.pitch_cm){meta.push("栅距 "+d.pitch_cm+"cm");}
   if(d.r_fuel_cm){meta.push("燃料半径 "+d.r_fuel_cm+"cm");}
   if(d.r_clad_out_cm){meta.push("包壳外径 "+d.r_clad_out_cm+"cm");}
   if(d.height_cm){meta.push("高度 "+d.height_cm+"cm");}
   if(d.reflector){meta.push("反射层 "+d.reflector);}
   var compsLine="";
   if(d.components&&d.components.length){compsLine="<br>组件: "+escapeHtml(d.components.join("；"));}
   var fmts=[["stl","STL","三角网格实体（二进制，可直接导入CAD/Blender）"],["scad","SCAD","OpenSCAD参数化源码（可读可编辑）"],["dxf","DXF","2D截面工程图（AutoCAD R12）"]];
   var h='<div class="cad-meta">'+escapeHtml(meta.join(" | "))+compsLine+'</div><div class="cad-grid">';
   fmts.forEach(function(f){
    var info=d.files[f[0]]; if(!info){return;}
    var kb=Math.max(1,Math.round(info.size/1024));
    var tag=info.hit?'<span class="cad-tag hit">缓存命中</span>':'<span class="cad-tag gen">已生成</span>';
    h+='<a class="cad-card" href="'+info.url+'" download="reactor_'+d.sig+'.'+f[0]+'"><div class="cad-fmt">'+f[1]+'</div><div class="cad-desc">'+f[2]+'</div><div class="cad-size">'+kb+' KB '+tag+'</div></a>';
   });
   h+='</div>';
   CDB.innerHTML=h;
   // auto-load the generated STL into the 3D viewer
   if(d.files && d.files.stl){ V3D_PITCH=d.pitch_cm||1.26; loadSTL(d.files.stl.url, d.color_map); }
  })
  .catch(function(e){CDB.innerHTML='<div class="img-empty" style="color:var(--err)">网络错误: '+escapeHtml(String(e))+'</div>';})
  .then(function(){CAD.disabled=false;});
});

/* ---------- 3D viewer (offline WebGL, no external libs) ---------- */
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
    V3D.innerHTML='<div class="v3d-empty" style="color:var(--err)">浏览器不支持WebGL</div>';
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
  ].join("\n");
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
  ].join("\n");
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
  V3DI.textContent="正在加载STL...";
  fetch(url).then(function(resp){
    if(!resp.ok){throw new Error("HTTP "+resp.status);}
    return resp.arrayBuffer();
  }).then(function(buf){
    if(buf.byteLength<84){throw new Error("STL文件过小");}
    var dv=new DataView(buf);
    var nTri=dv.getUint32(80,true);
    var need=84+nTri*50;
    if(buf.byteLength<need){throw new Error("STL不完整: 需"+need+"实有"+buf.byteLength);}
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
      var htm='<div style="color:#6ba8e0;font-weight:600;margin-bottom:3px">材料分色</div>';
      for(var li=0;li<V3D_CMAP.length;li++){
        var bd=V3D_CMAP[li];
        var cc="rgb("+Math.round(bd.color[0]*255)+","+Math.round(bd.color[1]*255)+","+Math.round(bd.color[2]*255)+")";
        htm+='<div style="display:flex;align-items:center;gap:5px;margin:2px 0"><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:'+cc+';border:1px solid #000"></span><span style="color:#e0e0e0">'+bd.label+'</span></div>';
      }
      V3D_LEGEND.innerHTML=htm;
      V3D.appendChild(V3D_LEGEND);
    }
    V3DI.textContent="已加载 · "+nTri+" 三角面 · 包围盒 "+ext[0].toFixed(1)+"×"+ext[1].toFixed(1)+"×"+ext[2].toFixed(1)+" cm";
  }).catch(function(err){
    console.error("STL load failed:", err);
    V3DI.innerHTML='<span style="color:var(--err)">3D模型加载失败: '+escapeHtml(String(err.message||err))+'</span>';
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
     if(!d.ok){addLine("  \u2717 脚本生成失败: "+(d.error||""),"err"); setHint(d.error||"脚本生成失败","err"); return;}
     addLine("  \u2713 OpenMC脚本已生成 ("+d.lines+"行, "+d.size+"字节)","ok");
     addLine("    含: 几何 + 材料 + 温度 + 密度 + settings，可直接 python "+d.filename+" 运行","muted");
     var a=document.createElement("a"); a.href=d.url; a.download=d.filename; document.body.appendChild(a); a.click(); a.remove();
     setHint("OpenMC脚本已下载","ok");
   })
   .catch(function(e){addLine("  \u2717 网络错误: "+e,"err");})
   .then(function(){SCR.disabled=false;});
});

/* ---------- parse preview ---------- */
PARSE.addEventListener("click",function(){
 if(!validateInput()){return;}
 PARSE.disabled=true; setStatus('<span class="spin"></span> 解析中...'); clearConsole();
 addLine("$ 解析预览（不执行仿真）...","cmd");
 var body={query:Q.value, want_image:!$("noImg").checked};
 var ov=collectOverrides(); if(Object.keys(ov).length){body.overrides=ov;}
 fetch("/api/parse",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})
  .then(function(r){return r.json();})
  .then(function(d){
   if(!d.ok){addLine("  ✗ "+d.error,"err"); setHint(d.error,"err"); setStatus(""); return;}
   var p=d.params||{};
   addLine("  ✓ 解析成功 ["+d.confidence+"置信度]","ok");
   var showKeys=["fuel","enrichment","moderator","d2o_fraction","clad_material","clad_density","geometry_type","lattice_type","lattice_size","n_pins","n_guide_tubes","guide_tube_inner_cm","guide_tube_outer_cm","n_measurement_tubes","n_control_rods","control_rod_material","n_burnable_poison","gd2o3_wt_pct","boron_ppm","pressure_MPa","pitch_cm","temp_K","r_fuel_cm","r_clad_in_cm","r_clad_out_cm","fuel_density","fuel_td_pct","height_cm","reflector_material","reflector_thickness_cm","reflector_sides","water_density","moderator_density","moderator_density_explicit","u_isotopics"];
   showKeys.forEach(function(k){var v=p[k]; if(v!=null&&v!==""){addLine("    "+k+" = "+(typeof v==="object"?JSON.stringify(v):v));}});
   if(d.missing&&d.missing.length){addLine("  ⚠ 缺失: "+d.missing.join(", "),"warn");}
   if(d.unsupported&&d.unsupported.length){addLine("  ⚠ 非级联: "+d.unsupported.join("; ")+" → 走VM","warn");}
   if(d.image_url && !$("noImg").checked){showImage(d.image_url,"预览构型图"); addLine("  ✓ 构型图已生成","ok");}
   setHint("解析完成，校验通过","ok");
   /* also render a live param table in the result panel */
   showResult({params:p, k_eff:null});
  })
  .catch(function(e){addLine("  ✗ 网络错误: "+e,"err"); setHint("请求失败","err");})
  .then(function(){PARSE.disabled=false; setStatus("");});
});

/* ---------- run (SSE) ---------- */
RUN.addEventListener("click",function(){
 if(!validateInput()){return;}
 RUN.disabled=true; PARSE.disabled=true; clearConsole(); setHint("","");
 RB.innerHTML='<div class="result-empty"><span class="spin"></span> 仿真运行中...</div>';
 setStatus('<span class="spin"></span> 运行中...');
 var body={query:Q.value, force_run:$("forceRun").checked, want_image:!$("noImg").checked};
 var ov=collectOverrides(); if(Object.keys(ov).length){body.overrides=ov;}

 fetch("/api/run",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})
  .then(function(resp){
   var reader=resp.body.getReader(); var dec=new TextDecoder(); var buf="";
   function pump(){
    reader.read().then(function(res){
     if(res.done){finishRun(); return;}
     buf+=dec.decode(res.value,{stream:true});
     var idx;
     while((idx=buf.indexOf("\n\n"))>=0){
      handleSSE(buf.slice(0,idx));
      buf=buf.slice(idx+2);
     }
     pump();
    });
   }
   pump();
  })
  .catch(function(e){addLine("  ✗ 连接失败: "+e,"err"); finishRun();});
});

function handleSSE(raw){
 var evt="message",dataStr="";
 raw.split("\n").forEach(function(l){
  if(l.indexOf("event: ")===0){evt=l.slice(7);}
  else if(l.indexOf("data: ")===0){dataStr+=l.slice(6);}
 });
 var d={};
 try{d=JSON.parse(dataStr);}catch(e){}
 if(evt==="console"){addLine(d.line||"", d.cls||null);}
 else if(evt==="image"){ if(d.url){showImage(d.url,"构型截面图");} }
 else if(evt==="result"){showResult(d);}
 else if(evt==="error"){addLine("  ✗ "+d.message,"err"); setHint(d.message,"err");}
 else if(evt==="done"){addLine("  [完成] 退出码 "+d.rc,"muted");}
}
function finishRun(){ RUN.disabled=false; PARSE.disabled=false; setStatus(""); }

Q.addEventListener("keydown",function(e){ if((e.ctrlKey||e.metaKey)&&e.key==="Enter"){ e.preventDefault(); RUN.click(); }});
