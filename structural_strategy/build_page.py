# -*- coding: utf-8 -*-
"""生成交互式网页工具 rebalance_tool.html（自包含，双击即可用）。

页面功能：
- 输入一次调样的调入/调出名单与生效日；
- 调级联资金流模型（与 tool.py / 回测同一套逻辑）；
- 输出逐股分类、净流量、冲击比、建议动作、卫星权重、关键日期；
- 内嵌历史同类事件的分组统计，便于对比。

用法：python structural_strategy/build_page.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from structural_strategy.cascade import (load_csi300_snapshots,
                                             load_csi500_snapshots, load_stock_names)
    from structural_strategy.tool import load_adv_map, PACKAGE_DIR
    from structural_strategy.config import DEFAULT_OUTPUT_DIR
else:
    from .cascade import (load_csi300_snapshots, load_csi500_snapshots, load_stock_names)
    from .tool import load_adv_map, PACKAGE_DIR
    from .config import DEFAULT_OUTPUT_DIR

OUT_DIR = Path(__file__).resolve().parent


def build_data(data_root: str) -> dict:
    adv_map, asof = load_adv_map(data_root)
    names = load_stock_names(data_root)
    csi300_snaps = load_csi300_snapshots(data_root)
    csi500_snaps = load_csi500_snapshots(data_root)
    csi300 = sorted(csi300_snaps[-1][1])
    csi500 = sorted(csi500_snaps[-1][1])

    # 历史同类事件（级联路径分组，来自回测的事件研究）
    analogs = []
    raw_p = OUT_DIR / "outputs" / "flow_event_raw.csv"
    if raw_p.exists():
        raw = pd.read_csv(raw_p, parse_dates=["effective"])
        for (action, cascade), g in raw.groupby(["action", "cascade"]):
            analogs.append({
                "action": "调入" if action == "add" else "调出",
                "cascade": cascade,
                "n": int(len(g)),
                "n_events": int(g["effective"].nunique()),
                "ex_mean": float(g["ex"].mean()),
                "win": float((g["ex"] > 0).mean()),
            })
        analogs.sort(key=lambda r: (r["action"], r["cascade"]))

    # 示例：最近一次实际调样
    demo = {"effective": "", "adds": [], "rems": []}
    ev_p = OUT_DIR / "outputs" / "flow_rows.csv"
    if ev_p.exists():
        fr = pd.read_csv(ev_p, parse_dates=["effective"])
        last = fr["effective"].max()
        g = fr[fr["effective"] == last]
        demo = {
            "effective": str(last.date()),
            "adds": sorted(g.loc[g.action == "add", "code"]),
            "rems": sorted(g.loc[g.action == "rem", "code"]),
        }

    return {
        "adv": {c: round(a / 1e8, 2) for c, a in adv_map.items() if a and a > 0},
        "names": names,
        "csi300": csi300,
        "csi500": csi500,
        "snap_csi300": str(csi300_snaps[-1][0].date()),
        "snap_csi500": str(csi500_snaps[-1][0].date()),
        "adv_asof": asof,
        "analogs": analogs,
        "demo": demo,
        "defaults": {
            "aum300_yi": 16000, "aum500_yi": 4500, "aum1000_yi": 2200,
            "cascade_mult": 2.5, "allocation": 0.20,
            "strong_ratio": 1.0, "medium_ratio": 0.3,
        },
    }


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>指数调样预测工具 · 级联资金流模型</title>
<style>
:root{--bg:#f6f7fb;--card:#fff;--ink:#1f2430;--sub:#6b7280;--line:#e5e7eb;
--green:#0e9f6e;--green-bg:#e6f7f0;--red:#e02424;--red-bg:#fdeaea;
--blue:#2563eb;--amber:#b45309;--amber-bg:#fff4dd;--grey-bg:#f3f4f6;}
*{box-sizing:border-box}
body{margin:0;font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif;
background:var(--bg);color:var(--ink);font-size:14px;line-height:1.5}
.wrap{max-width:1180px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 4px}
.sub{color:var(--sub);font-size:13px;margin-bottom:20px}
.grid{display:grid;gap:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:16px 18px;box-shadow:0 1px 3px rgba(16,24,40,.05)}
.card h2{font-size:15px;margin:0 0 10px}
.row{display:flex;flex-wrap:wrap;gap:12px}
.field{display:flex;flex-direction:column;gap:4px;min-width:150px}
.field label{font-size:12px;color:var(--sub)}
.field input,.field select,textarea{border:1px solid var(--line);border-radius:8px;
padding:7px 9px;font-size:13px;font-family:inherit;background:#fff}
textarea{width:100%;min-height:84px;resize:vertical;font-family:ui-monospace,Consolas,monospace}
.hint{font-size:11px;color:var(--sub)}
button{border:0;border-radius:8px;padding:9px 16px;font-size:13px;cursor:pointer;
font-family:inherit;background:var(--blue);color:#fff}
button.ghost{background:#fff;color:var(--ink);border:1px solid var(--line)}
button:hover{filter:brightness(.96)}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:14px}
.stat{border-radius:10px;padding:10px 12px;background:var(--grey-bg)}
.stat b{display:block;font-size:20px}
.stat span{font-size:12px;color:var(--sub)}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:13px}
th{background:var(--grey-bg);text-align:left;padding:7px 9px;font-weight:600;
position:sticky;top:0;font-size:12px;color:var(--sub)}
td{padding:6px 9px;border-top:1px solid var(--line)}
tr:hover td{background:#fafbff}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px}
.tag.in{background:var(--green-bg);color:var(--green)}
.tag.out{background:var(--red-bg);color:var(--red)}
.tag.watch{background:var(--amber-bg);color:var(--amber)}
.tag.neutral{background:var(--grey-bg);color:var(--sub)}
.warn{color:var(--amber);font-size:12px}
.pill-num{font-variant-numeric:tabular-nums}
.note{font-size:12px;color:var(--sub);margin-top:10px}
.footer{margin-top:28px;font-size:12px;color:var(--sub)}
#results{display:none}
.two{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:800px){.two{grid-template-columns:1fr}}
.scroll{max-height:520px;overflow:auto;border:1px solid var(--line);border-radius:8px}
.scroll table{margin-top:0}
.legend{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;font-size:12px}
</style>
</head>
<body>
<div class="wrap">
<h1>指数调样预测工具</h1>
<div class="sub">级联资金流模型 · 输入新一轮调入/调出名单，得到净被动资金流、冲击比、分类与交易计划。
成分快照：沪深300 截至 <b>__SNAP300__</b>，中证500 截至 <b>__SNAP500__</b>；成交额(ADV) 截至 <b>__ADVASOF__</b>。</div>

<div class="card">
  <h2>① 模型参数（可调）</h2>
  <div class="row">
    <div class="field"><label>沪深300 被动跟踪规模（亿元）</label><input id="aum300" type="number" step="100"></div>
    <div class="field"><label>中证500 被动跟踪规模（亿元）</label><input id="aum500" type="number" step="100"></div>
    <div class="field"><label>中证1000 被动跟踪规模（亿元）</label><input id="aum1000" type="number" step="100"></div>
    <div class="field"><label>级联权重放大系数</label><input id="mult" type="number" step="0.1"></div>
    <div class="field"><label>强流入/流出阈值（冲击比）</label><input id="strong" type="number" step="0.1"></div>
    <div class="field"><label>流入/流出阈值（冲击比）</label><input id="medium" type="number" step="0.1"></div>
    <div class="field"><label>卫星资金占比</label><input id="alloc" type="number" step="0.05"></div>
    <div class="field"><label>卫星权重</label><select id="satw"><option value="equal">等权</option><option value="impact">按冲击比</option></select></div>
  </div>
  <div class="note">净流量（等权代理）：直接腿 = AUM/N；级联腿 = AUM/N × 放大系数（迁入/迁出股在目标指数中通常为大权重）。</div>
</div>

<div class="card" style="margin-top:16px">
  <h2>② 本轮调样输入</h2>
  <div class="row">
    <div class="field" style="min-width:200px"><label>生效日（6月/12月第二个星期五后的首个交易日）</label><input id="eff" type="date"></div>
    <div class="field" style="min-width:180px"><label>情景与权重</label>
      <label style="display:flex;gap:6px;align-items:center;font-size:13px;color:var(--ink)">
        <input type="checkbox" id="assume500" style="width:auto"> 未证实承接的调出按“进500”处理</label>
    </div>
  </div>
  <div class="two" style="margin-top:10px">
    <div><label style="font-size:12px;color:var(--sub)">调入名单（每行一个 6 位代码）</label>
      <textarea id="adds" placeholder="601825&#10;688047&#10;..."></textarea></div>
    <div><label style="font-size:12px;color:var(--sub)">调出名单（每行一个 6 位代码）</label>
      <textarea id="rems" placeholder="600000&#10;600016&#10;..."></textarea></div>
  </div>
  <div style="margin-top:10px">
    <label style="font-size:12px;color:var(--sub)">调出承接说明（可选，每行 代码=csi500 / 代码=csi1000 / 代码=none）</label>
    <textarea id="cascade" style="min-height:48px" placeholder="600000=csi500&#10;600016=none"></textarea>
  </div>
  <div class="row" style="margin-top:14px">
    <button onclick="compute()">计算预测结果</button>
    <button class="ghost" onclick="loadDemo()">载入示例（最近一期实际调样）</button>
    <button class="ghost" onclick="exportCsv()">导出 CSV</button>
    <button class="ghost" onclick="clearAll()">清空</button>
  </div>
  <div class="note" id="inputWarn"></div>
</div>

<div id="results">
  <div class="card" style="margin-top:16px">
    <h2>③ 汇总</h2>
    <div class="summary" id="summary"></div>
    <div class="note" id="planDates"></div>
  </div>

  <div class="card" style="margin-top:16px">
    <h2>④ 逐股预测</h2>
    <div class="scroll"><table id="tbl">
      <thead><tr>
        <th>代码</th><th>名称</th><th>动作</th><th>级联路径</th>
        <th>净流量(亿)</th><th>ADV20(亿)</th><th>冲击比</th><th>分类</th>
        <th>建议</th><th>卫星权重</th><th>提示</th>
      </tr></thead><tbody id="tbody"></tbody>
    </table></div>
    <div class="legend">
      <span class="tag in">强流入 → 卫星买入</span><span class="tag out">强流出 → 核心规避</span>
      <span class="tag watch">观望</span><span class="tag neutral">中性</span>
    </div>
  </div>

  <div class="card" style="margin-top:16px">
    <h2>⑤ 历史同类事件（回测统计，T 为窗口定义）</h2>
    <div class="note">调入：公告日收盘(T-10)→生效日前一交易日(T-1)；调出：T-1→生效后20个交易日。超额基准 = 全池等权。</div>
    <table id="analogTbl"><thead><tr>
      <th>动作</th><th>级联路径</th><th>样本股次</th><th>事件数</th><th>平均超额</th><th>胜率</th>
    </tr></thead><tbody id="analogBody"></tbody></table>
  </div>
</div>

<div class="footer">
模型说明：净被动资金流 = Σ(±AUM/N)，级联承接按放大系数加权；冲击比 = 净流量 / 20日日均成交额。
分类阈值与权重均为假设参数。公告日≈生效日前10个交易日、卖出日=生效日前一交易日，按跳过周末近似。
本工具仅用于行为金融学研究演示，不构成投资建议。
</div>
</div>

<script>
const DATA = __DATA__;

const $ = id => document.getElementById(id);
const csi300 = new Set(DATA.csi300);
const csi500 = new Set(DATA.csi500);
const NAMES = DATA.names;
const ADV = DATA.adv;

function parseLines(id){
  return [...new Set($(id).value.split(/[\s,，]+/).map(s=>s.trim()).filter(Boolean)
          .map(s=>s.padStart(6,"0")).filter(s=>/^\d{6}$/.test(s)))];
}
function parseCascade(){
  const m = {};
  $("cascade").value.split(/[\s,，]+/).filter(Boolean).forEach(t=>{
    const [c,p] = t.split("=");
    if(!c||!p) return;
    const code = c.trim().padStart(6,"0");
    const path = p.trim().toLowerCase();
    if(["csi500","500"].includes(path)) m[code]="csi500";
    else if(["csi1000","1000"].includes(path)) m[code]="csi1000";
    else if(["none","无"].includes(path)) m[code]="none";
  });
  return m;
}
function bizOffset(d,n){ // 近似交易日：跳过周末
  const step = n<0?-1:1;
  for(let i=0;i<Math.abs(n);i++){
    d = new Date(d.getTime());
    d.setDate(d.getDate()+step);
    while(d.getDay()===0||d.getDay()===6) d.setDate(d.getDate()+step);
  }
  return d;
}
const fmtDate = d => d.toISOString().slice(0,10);

function classify(code, action, params, cascadeMap, assume500){
  // 返回 {cascadeDesc, net(元)}
  const w300 = params.aum300/300, w500 = params.aum500/500,
        wc500 = params.aum500/500*params.mult,
        wc1000 = params.aum1000/1000*params.mult;
  if(action==="add"){
    const in500 = csi500.has(code) && !csi300.has(code);
    let net = w300, desc = "500 之外新进（承接纯净流入）";
    if(in500){ net = w300 - wc500; desc = "原中证500 成分（有被动卖出对冲）"; }
    return {desc, net, path: in500 ? "from_csi500" : "from_outside"};
  }
  // removal
  let net = -w300, desc = "未见中证500 承接（净卖出主导）", path = "no_catch";
  const ov = cascadeMap[code];
  if(ov==="csi500"){ net = -w300+wc500; desc="迁入中证500（用户指定承接）"; path="to_csi500"; }
  else if(ov==="csi1000"){ net = -w300+wc1000; desc="迁入中证1000（用户指定承接，规模较小）"; path="to_csi1000"; }
  else if(ov==="none"){ net = -w300; desc="无承接（用户指定）"; path="no_catch"; }
  else if(assume500){ net = -w300+wc500; desc="迁入中证500（乐观情景假设）"; path="to_csi500_assumed"; }
  return {desc, net, path};
}
function bucketOf(net, adv, params){
  if(!adv || adv<=0 || net===0) return "neutral";
  const r = net/(adv*1e8), a = Math.abs(r);
  if(a < params.medium) return "neutral";
  const lvl = a>=params.strong ? "strong":"mid";
  return r>0 ? (lvl==="strong"?"strong_in":"inflow") : (lvl==="strong"?"strong_out":"outflow");
}
const BUCKET_TXT = {strong_in:"强流入",inflow:"流入",weak_in:"弱流入",neutral:"中性",
  weak_out:"弱流出",outflow:"流出",strong_out:"强流出"};

function compute(){
  const params = {
    aum300: parseFloat($("aum300").value)*1e8,
    aum500: parseFloat($("aum500").value)*1e8,
    aum1000: parseFloat($("aum1000").value)*1e8,
    mult: parseFloat($("mult").value),
    strong: parseFloat($("strong").value),
    medium: parseFloat($("medium").value),
  };
  const adds = parseLines("adds"), rems = parseLines("rems");
  if(!adds.length && !rems.length){ alert("请至少输入一只调入或调出代码"); return; }
  if(!$("eff").value){ alert("请选择生效日"); return; }
  const cascadeMap = parseCascade();
  const assume500 = $("assume500").checked;
  const rows = [];
  const future = new Date($("eff").value) > new Date(DATA.snap_csi300);
  const warnFor = (code, action)=>{
    if(!future) return "";
    if(action==="add" && csi300.has(code)) return "快照中已是沪深300成分，请核对名单";
    if(action==="rem" && !csi300.has(code)) return "快照中不是沪深300成分，请核对名单";
    return "";
  };
  for(const [action, codes] of [["add",adds],["rem",rems]]){
    for(const code of codes){
      const info = classify(code, action, params, cascadeMap, assume500);
      const adv = ADV[code] || 0;
      const ratio = adv>0 ? info.net/(adv*1e8) : null;
      const bucket = bucketOf(info.net, adv, params);
      let advise;
      if(action==="add") advise = (bucket==="strong_in"||bucket==="inflow") ? "卫星买入"
                            : (bucket==="weak_in" ? "谨慎买入" : "仅跟踪");
      else advise = (bucket==="outflow"||bucket==="strong_out") ? "核心规避"
                    : (bucket==="neutral"||bucket==="weak_out" ? "观望（有承接）" : "观望");
      rows.push({code, name:NAMES[code]||"", action, desc:info.desc,
        net:info.net/1e8, adv, ratio, bucket, advise, warn:warnFor(code,action)});
    }
  }
  // 卫星权重
  let cands = rows.filter(r=>r.advise==="卫星买入");
  let weights = {};
  if(cands.length){
    const mode = $("satw").value;
    if(mode==="impact"){
      let scores = cands.map(r=>Math.max(r.ratio||0, .01));
      const mean = scores.reduce((a,b)=>a+b,0)/scores.length;
      scores = scores.map(s=>Math.min(s, 3*mean));
      const tot = scores.reduce((a,b)=>a+b,0);
      cands.forEach((r,i)=>weights[r.code]=scores[i]/tot);
    } else {
      cands.forEach(r=>weights[r.code]=1/cands.length);
    }
  }
  rows.forEach(r=>r.weight = weights[r.code]||null);

  render(params, rows, adds.length, rems.length, future);
}

function render(params, rows, nAdd, nRem, future){
  const eff = new Date($("eff").value);
  const ann = bizOffset(eff,-10), exitD = bizOffset(eff,-1);
  const sat = rows.filter(r=>r.advise==="卫星买入");
  const avoid = rows.filter(r=>r.advise==="核心规避");
  const watch = rows.filter(r=>r.advise.startsWith("观望"));
  const alloc = parseFloat($("alloc").value);

  const stats = [
    ["调入 / 调出", nAdd+" / "+nRem],
    ["卫星买入", sat.length+" 只"],
    ["核心规避", avoid.length+" 只"],
    ["观望", watch.length+" 只"],
    ["卫星资金", Math.round(alloc*100)+"%"],
  ];
  $("summary").innerHTML = stats.map(s=>`<div class="stat"><b>${s[1]}</b><span>${s[0]}</span></div>`).join("");
  $("planDates").innerHTML = `关键日期（近似）：公告/卫星买入日 <b>${fmtDate(ann)}</b>（生效日前10个交易日），
    生效日 <b>${fmtDate(eff)}</b>，卫星卖出日 <b>${fmtDate(exitD)}</b>；核心组合在公告→生效后20个交易日内规避“核心规避”名单。`;
  $("inputWarn").innerHTML = future
    ? `⚠ 成分快照截至 ${DATA.snap_csi300}，早于本轮生效日：级联路径基于“当前成分 + 你的承接说明”推断，公告后请以官方名单更新。`
    : "";

  const cls = r => r.action==="add" ? "in":"out";
  $("tbody").innerHTML = rows.map(r=>{
    const advTxt = r.adv>0 ? r.adv.toFixed(2) : "—";
    const ratioTxt = r.ratio!==null ? r.ratio.toFixed(2) : "—";
    const wTxt = r.weight ? (r.weight*100).toFixed(1)+"%" : "—";
    const tag = r.advise==="卫星买入"?"in":r.advise==="核心规避"?"out"
              : r.advise.startsWith("观望")?"watch":"neutral";
    return `<tr><td class="pill-num">${r.code}</td><td>${r.name}</td>
      <td><span class="tag ${cls(r)}">${r.action==="add"?"调入":"调出"}</span></td>
      <td>${r.desc}</td>
      <td class="pill-num" style="color:${r.net>0?"var(--green)":"var(--red)"}">${r.net>0?"+":""}${r.net.toFixed(1)}</td>
      <td class="pill-num">${advTxt}</td>
      <td class="pill-num">${ratioTxt}</td>
      <td>${BUCKET_TXT[r.bucket]||r.bucket}</td>
      <td><span class="tag ${tag}">${r.advise}</span></td>
      <td class="pill-num">${wTxt}</td>
      <td class="warn">${r.warn||""}</td></tr>`;
  }).join("");

  $("analogBody").innerHTML = DATA.analogs.map(a=>{
    const lab = a.cascade==="from_outside"?"500 外新进"
      : a.cascade==="from_csi500"?"原中证500 迁入"
      : a.cascade==="to_csi500"?"迁入中证500（有承接）"
      : a.cascade==="no_catch"?"无承接":"其他";
    const col = a.ex_mean>0 ? "var(--green)":"var(--red)";
    return `<tr><td>${a.action}</td><td>${lab}</td><td class="pill-num">${a.n}</td>
      <td class="pill-num">${a.n_events}</td>
      <td class="pill-num" style="color:${col}">${(a.ex_mean*100).toFixed(2)}%</td>
      <td class="pill-num">${(a.win*100).toFixed(0)}%</td></tr>`;
  }).join("");

  window.__rows = rows;
  $("results").style.display = "block";
  $("results").scrollIntoView({behavior:"smooth"});
}

function exportCsv(){
  const rows = window.__rows||[];
  if(!rows.length){ alert("请先计算"); return; }
  const head = "代码,名称,动作,级联路径,净流量(亿),ADV20(亿),冲击比,分类,建议,卫星权重,提示";
  const lines = rows.map(r=>[r.code,r.name,r.action==="add"?"调入":"调出",r.desc,
    r.net.toFixed(2), r.adv>0?r.adv.toFixed(2):"", r.ratio!==null?r.ratio.toFixed(2):"",
    BUCKET_TXT[r.bucket]||r.bucket, r.advise, r.weight?(r.weight*100).toFixed(1)+"%":"",
    r.warn||""].join(","));
  const blob = new Blob(["\ufeff"+head+"\n"+lines.join("\n")], {type:"text/csv;charset=utf-8"});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "rebalance_plan.csv";
  a.click();
}
function loadDemo(){
  if(!DATA.demo.effective){ alert("无示例数据"); return; }
  $("eff").value = DATA.demo.effective;
  $("adds").value = DATA.demo.adds.join("\n");
  $("rems").value = DATA.demo.rems.join("\n");
  compute();
}
function clearAll(){
  $("adds").value=""; $("rems").value=""; $("cascade").value="";
  $("results").style.display="none"; $("inputWarn").innerHTML="";
}

// 初始化默认参数
(function init(){
  const d = DATA.defaults;
  $("aum300").value=d.aum300_yi; $("aum500").value=d.aum500_yi; $("aum1000").value=d.aum1000_yi;
  $("mult").value=d.cascade_mult; $("strong").value=d.strong_ratio;
  $("medium").value=d.medium_ratio; $("alloc").value=d.allocation;
})();
</script>
</body>
</html>
"""


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default=None)
    args = ap.parse_args()
    data_root = args.data_root or str(Path(__file__).resolve().parent.parent / "roe_factor")

    data = build_data(data_root)
    html = (TEMPLATE
            .replace("__DATA__", json.dumps(data, ensure_ascii=False))
            .replace("__SNAP300__", data["snap_csi300"])
            .replace("__SNAP500__", data["snap_csi500"])
            .replace("__ADVASOF__", data["adv_asof"]))
    out = OUT_DIR / "rebalance_tool.html"
    out.write_text(html, encoding="utf-8")
    print(f"已生成：{out}（{out.stat().st_size/1024:.0f} KB）")
    print("双击用浏览器打开即可使用。")


if __name__ == "__main__":
    main()
