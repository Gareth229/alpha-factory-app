"""Visual layer: the quiet "Elegantly Silent" theme on deep midnight navy (steel-blue accent, ice text).

Everything visual lives here so app.py stays about behaviour. CSS targets
Streamlit's stable data-testid hooks and st.container(key=...) classes
(".st-key-<key>").
"""
from __future__ import annotations

import base64
import html
import math
import random
from datetime import datetime

import streamlit as st

PALETTE = dict(
    ink="#E6EDF7", slate="#B9C8DC", accent="#5B8FD1", ice="#1B3557", surface="#081426", panel="#0E1D33",
    hairline="#1C3150", muted="#8597B0", pass_="#4FBF8F", fail="#E57373", warn="#E3AA4E",
)

CSS = r"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap');

:root{
  --ink:#E6EDF7; --slate:#B9C8DC; --accent:#5B8FD1; --accent-deep:#4378BC; --ice:#1B3557; --ice-soft:#132A47;
  --surface:#081426; --panel:#0E1D33; --rail:#0A1830; --hair:#1C3150; --hair-strong:#284468; --muted:#8597B0;
  --pass:#4FBF8F; --fail:#E57373; --warn:#E3AA4E;
  --r:10px; --r-sm:8px; --ease: cubic-bezier(.2,.7,.2,1);
}

/* ---------- canvas ---------- */
html, body, [data-testid="stApp"]{ font-family: Inter, "Segoe UI Variable", "Segoe UI", system-ui, sans-serif; }
[data-testid="stApp"]{ background: var(--surface); color: var(--ink); }
[data-testid="stHeader"]{ background: transparent; }
[data-testid="stToolbar"]{ opacity:.35 }
.block-container{ padding-top: 1.1rem !important; padding-bottom: 4rem !important; max-width: 1140px; }
[data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] > div{ animation: af-fade .12s ease-out both; }
@keyframes af-fade{ from{opacity:0} to{opacity:1} }
/* an opacity animation makes each wrapper a stacking context; keep the floating Ask button's wrappers out of it */
[data-testid="stVerticalBlock"] > div:has(.st-key-qa_fab), .st-key-qa_fab{ animation:none !important; }

/* ---------- type ---------- */
h1, h2, h3, h4{ letter-spacing:-.015em; color: var(--ink); font-weight:600 !important; }
h1{ font-size: 1.75rem !important; }
p, li, label, span{ color: var(--ink); }
small, .af-muted, [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p{ color: var(--muted) !important; }
code, pre, [data-testid="stCode"] *{ font-family: "JetBrains Mono", Consolas, monospace !important; }
[data-testid="stMarkdownContainer"] code{ background: var(--ice-soft); color: var(--slate); border-radius:6px; padding:1px 5px; font-size:.86em; }
a{ color: var(--accent); }

/* ---------- panels ---------- */
div[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]), .af-panel,
div[data-testid="stExpander"] details, div[data-testid="stForm"]{
  background: var(--panel) !important; border: 1px solid var(--hair) !important; border-radius: var(--r) !important;
  box-shadow: none; transition: box-shadow .15s var(--ease), border-color .15s; }
div[data-testid="stVerticalBlockBorderWrapper"]:hover{ box-shadow: 0 2px 8px -4px rgba(0,0,0,.35); }
div[data-testid="stPopoverBody"]{ background: var(--panel) !important; border:1px solid var(--hair) !important; border-radius: var(--r) !important;
  box-shadow: 0 12px 32px -12px rgba(0,0,0,.55); min-width: 300px; max-width: 460px; }

/* ---------- left rail (sidebar) ---------- */
section[data-testid="stSidebar"]{ background: var(--rail) !important; border-right: 1px solid var(--hair); min-width: 236px !important; max-width: 236px !important; }
section[data-testid="stSidebar"] .block-container, section[data-testid="stSidebar"] [data-testid="stSidebarContent"]{ padding-top: .6rem; }
section[data-testid="stSidebar"] [data-testid="stVerticalBlock"]{ gap: .1rem; }
.af-rail-group{ font-size:.66rem; letter-spacing:.12em; text-transform:uppercase; color: var(--muted); font-weight:600; margin: 1rem 0 .3rem .6rem; }
section[data-testid="stSidebar"] .stButton > button{ justify-content:flex-start !important; border:none !important; background:transparent !important;
  color: var(--slate) !important; font-weight:500 !important; padding:.38rem .6rem !important; min-height: 2.1rem; border-radius: var(--r-sm) !important; box-shadow:none !important; }
section[data-testid="stSidebar"] .stButton > button:hover{ background: var(--ice-soft) !important; color: var(--ink) !important; }
section[data-testid="stSidebar"] .stButton > button[kind="primary"]{ background: var(--ice) !important; color: var(--ink) !important; font-weight:600 !important; box-shadow: inset 2px 0 0 var(--accent) !important; }
section[data-testid="stSidebar"] .stButton > button p{ color: inherit !important; }
section[data-testid="stSidebar"] .stButton > button > div, section[data-testid="stSidebar"] .stButton > button > div > span{
  justify-content:flex-start !important; width:100%; text-align:left; }
section[data-testid="stSidebar"] .stButton > button > div > span{ display:flex !important; align-items:center; gap:.6rem; }
section[data-testid="stSidebar"] [data-testid="stSidebarHeader"]{ height: 2.2rem; min-height: 2.2rem; }
section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"]{ padding-top: .4rem; }
.af-rail-brand{ display:flex; align-items:center; gap:.55rem; padding:.2rem .5rem .6rem; border-bottom:1px solid var(--hair); margin-bottom:.4rem }
.af-rail-brand b{ font-weight:600; font-size:.95rem; color: var(--ink); line-height:1.15 }
.af-rail-brand small{ display:block; font-size:.7rem; color: var(--muted) }
.af-rail-foot{ font-size:.72rem; color: var(--muted); padding: 1.4rem .55rem .4rem; }

/* ---------- header ---------- */
.st-key-topbar{ border-bottom:1px solid var(--hair); padding: 0 0 .7rem; margin-bottom: 1.4rem; }
.af-brand{ display:flex; align-items:center; gap:.6rem; white-space:nowrap }
.af-brand span{ font-weight:600; font-size:1.02rem; color: var(--ink); letter-spacing:-.01em }
.af-brand em{ font-style:normal; font-size:.75rem; color: var(--muted); margin-left:.15rem }
.st-key-topbar [data-testid="stPopover"] button{ min-height: 2.2rem; font-size:.85rem; }

/* status chips */
.af-chips{ display:flex; flex-wrap:wrap; gap:.4rem; justify-content:flex-end; align-items:center; }
.af-chip{ display:inline-flex; align-items:center; gap:.38rem; padding:.18rem .55rem; border-radius:999px; font-size:.72rem; font-weight:500;
  color: var(--slate); background: var(--panel); border:1px solid var(--hair); white-space:nowrap }
.af-dot{ width:7px; height:7px; border-radius:50%; background: var(--hair-strong); }
.af-dot.live{ background: var(--pass); }
.af-dot.warn{ background: var(--warn); }
.af-dot.bad{ background: var(--fail); }
.af-dot.demo{ background: var(--accent); }

/* ---------- buttons ---------- */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button, .stLinkButton > a, [data-testid="stPopover"] > div > button{
  border-radius: var(--r-sm) !important; border: 1px solid var(--hair-strong) !important; background: var(--panel) !important;
  color: var(--ink) !important; font-weight: 500 !important; box-shadow:none !important;
  transition: background .12s, border-color .12s, color .12s !important; }
.stButton > button:hover, .stDownloadButton > button:hover, .stFormSubmitButton > button:hover, .stLinkButton > a:hover, [data-testid="stPopover"] > div > button:hover{
  border-color: var(--accent) !important; color: var(--accent-deep) !important; }
button[kind="primary"], button[kind="primaryFormSubmit"], .stLinkButton > a[kind="primary"]{
  background: var(--accent) !important; border-color: var(--accent) !important; color:#fff !important; }
button[kind="primary"] p, button[kind="primaryFormSubmit"] p, button[kind="primary"] span{ color: var(--on-accent) !important; }
button[kind="primary"]:hover, button[kind="primaryFormSubmit"]:hover{ background: var(--accent-deep) !important; border-color: var(--accent-deep) !important; color:#fff !important; }
button:disabled, button[disabled]{ opacity:.45 !important; }
button[kind="tertiary"]{ border:none !important; background:transparent !important; color: var(--accent) !important; padding-left:0 !important; }
button[kind="tertiary"] p{ color: var(--accent) !important; }
button[kind="tertiary"]:hover p{ color: var(--accent-deep) !important; }
button:focus-visible{ outline: 2px solid var(--accent) !important; outline-offset: 2px; }

/* ---------- inputs ---------- */
[data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="textarea"], [data-testid="stNumberInputContainer"]{
  background: var(--panel) !important; border: 1px solid var(--hair-strong) !important; border-radius: var(--r-sm) !important; }
[data-baseweb="input"]:focus-within, [data-baseweb="select"] > div:focus-within, [data-baseweb="textarea"]:focus-within{
  border-color: var(--accent) !important; box-shadow: 0 0 0 3px var(--ice) !important; }
input, textarea{ color: var(--ink) !important; }
[data-baseweb="tag"]{ background: var(--ice) !important; border-radius: 6px !important; }
[data-baseweb="tag"] span{ color: var(--ink) !important; }

/* ---------- tabs ---------- */
[data-baseweb="tab-list"]{ gap:1.4rem; border-bottom:1px solid var(--hair); }
[data-baseweb="tab"]{ padding:.5rem 0 !important; color: var(--muted) !important; background: transparent !important; }
[data-baseweb="tab"] p{ color: var(--muted) !important; font-weight:500 }
[data-baseweb="tab"][aria-selected="true"] p{ color: var(--ink) !important; font-weight:600 }
[data-baseweb="tab-highlight"]{ background: var(--accent) !important; height:2px !important; }
[data-baseweb="tab-border"]{ display:none !important; }

/* ---------- segmented controls ---------- */
[data-testid="stButtonGroup"] button{ border-radius: var(--r-sm) !important; }
[data-testid="stButtonGroup"] button[aria-checked="true"], [data-testid="stButtonGroup"] button[kind*="Active"]{
  background: var(--ice) !important; color: var(--ink) !important; border-color: var(--accent) !important; }

/* ---------- metrics ---------- */
[data-testid="stMetric"]{ padding: .8rem 1rem; border-radius: var(--r); background: var(--panel); border:1px solid var(--hair); }
[data-testid="stMetricLabel"] p{ color: var(--muted) !important; text-transform: uppercase; letter-spacing:.08em; font-size:.68rem !important; font-weight:600; }
[data-testid="stMetricValue"]{ font-family: "JetBrains Mono", monospace; font-weight:500; color: var(--ink); }

/* ---------- tables, code, alerts ---------- */
[data-testid="stDataFrame"], [data-testid="stTable"]{ border-radius: var(--r); overflow:hidden; border:1px solid var(--hair); }
[data-testid="stCode"] pre, pre{ background: #0B1A2E !important; border:1px solid var(--hair); border-radius: var(--r-sm) !important; }
[data-testid="stAlertContainer"], [data-testid="stAlert"] > div{ border-radius: var(--r-sm) !important; border: 1px solid var(--hair) !important; }
hr{ border-color: var(--hair) !important; }
[data-testid="stProgress"] > div > div > div > div{ background: var(--accent) !important; }
::-webkit-scrollbar{ width:10px; height:10px } ::-webkit-scrollbar-thumb{ background: #24395A; border-radius:10px } ::-webkit-scrollbar-track{ background: transparent }

/* ---------- home ---------- */
.af-hero{ position:relative; padding: 1.6rem 0 1.2rem; }
.af-hero h1{ font-size: clamp(1.9rem, 3.4vw, 2.6rem) !important; line-height:1.12; margin:0 !important; color: var(--ink) !important; font-weight:600 !important; }
.af-hero p{ color: var(--muted); font-size:1rem; margin-top:.7rem; max-width: 640px; }
.af-eyebrow{ display:inline-flex; gap:.5rem; align-items:center; font-size:.72rem; letter-spacing:.1em; text-transform:uppercase;
  color: var(--slate); margin-bottom: .9rem; font-weight:600 }
.af-wave{ display:none; }
.af-orb-num{ font-family:"JetBrains Mono", monospace; font-size:1.9rem; font-weight:500; color: var(--ink); line-height:1 }
.af-orb-label{ color: var(--muted); font-size:.74rem; text-transform:uppercase; letter-spacing:.1em; margin-top:.35rem }
.af-orb-title{ font-weight:600; font-size:1rem; margin:.6rem 0 .2rem }
.af-orb-text{ color: var(--muted); font-size:.88rem; min-height: 2.6em }
.af-step{ font-family:"JetBrains Mono", monospace; color: var(--accent); font-size:.72rem; letter-spacing:.1em; }

.af-signal-row{ display:grid; grid-template-columns: 88px 70px 64px 64px 1fr 130px; gap: 1rem; align-items:center;
  padding:.6rem .9rem; border-bottom: 1px solid var(--hair); }
.af-signal-row:last-child{ border-bottom: none; }
.af-signal-row:hover{ background: var(--ice-soft); }
.af-signal-row .num{ font-family:"JetBrains Mono", monospace; font-size:.86rem; }
.af-signal-row .expr{ font-family:"JetBrains Mono", monospace; font-size:.76rem; color: var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.af-signal-row.head{ color: var(--muted); font-size:.66rem; letter-spacing:.12em; text-transform:uppercase; font-weight:600; }
.af-signal-row.head:hover{ background:transparent }
.af-signal-row.head span{ color: var(--muted) }
.af-pill{ display:inline-flex; align-items:center; gap:.35rem; font-size:.74rem; font-weight:600; font-family:"JetBrains Mono", monospace; }
.af-pill::before{ content:""; width:7px; height:7px; border-radius:50%; background: var(--hair-strong); }
.af-pill.pass{ color: var(--pass) } .af-pill.pass::before{ background: var(--pass) }
.af-pill.fail{ color: var(--fail) } .af-pill.fail::before{ background: var(--fail) }
.af-pill.neutral{ color: var(--slate) }
.af-section-title{ font-size:.72rem; letter-spacing:.12em; text-transform:uppercase; color: var(--muted); margin: 2rem 0 .6rem; font-weight:600 }
.af-page-title{ margin: 0 0 1.3rem; }
.af-page-title h1{ font-size: 1.75rem !important; margin:0 !important; }
.af-page-title p{ color: var(--muted); margin:.3rem 0 0; font-size:.95rem }
.af-empty{ color: var(--muted); text-align:center; padding: 2rem 1rem; font-size:.92rem }
.af-footnote{ color: var(--muted); font-size:.76rem; margin-top:2rem; }
.af-footer{ border-top:1px solid var(--hair); margin-top: 3rem; padding-top: .8rem; display:flex; justify-content:space-between;
  color: var(--muted); font-size:.74rem; }
.af-footer span{ color: var(--muted); }

/* ---------- floating status (bottom right) ---------- */
[data-testid="stElementContainer"]:has(.af-status-float){ height:0; margin:0; }
.af-status-float{ position:fixed; right:18px; bottom:14px; z-index:60; padding:.3rem .4rem; border-radius:999px;
  background: var(--panel); border:1px solid var(--hair); box-shadow: 0 6px 18px -10px rgba(0,0,0,.5); }
.af-status-float .af-chip{ border-color: transparent; }
.af-rail-status .af-chips{ justify-content:flex-start; padding: .2rem .4rem 0; }
.st-key-dock_form{ border:none !important; background:transparent !important; box-shadow:none !important; padding:0 !important; backdrop-filter:none !important; }
.st-key-dock_form [data-testid="stForm"]{ border:none !important; background:transparent !important; box-shadow:none !important; padding:0 !important; backdrop-filter:none !important; }

/* ---------- phone ---------- */
@media (max-width: 760px){
  .block-container{ padding-left: .9rem !important; padding-right: .9rem !important; }
  .af-signal-row{ grid-template-columns: 70px 64px 56px 1fr; }
  .af-signal-row > span:nth-child(4), .af-signal-row > span:nth-child(6){ display:none; }
  .af-status-float{ left: 10px; right: 10px; bottom: 8px; border-radius: 12px; }
  .af-chips{ justify-content:flex-start !important; }
  .af-hero h1{ font-size: 1.7rem !important; }
}
/* =====================================================================
   LIQUID GLASS LAYER: deep navy canvas, slow liquid light, quant grid,
   floating frosted panels. Kept quiet: no neon, motion under 1%/s.
   ===================================================================== */
:root{
  --glass: rgba(var(--panel-rgb),.42); --glass-hi: rgba(var(--panel-hi-rgb),.55); --glass-rail: rgba(var(--rail-rgb),.62);
  --edge: rgba(var(--grid),.12); --edge-hi: rgba(var(--acc-rgb),.38);
  --lift: 0 24px 60px -28px rgba(0,0,0,.80), 0 2px 0 0 rgba(255,255,255,.025) inset;
  --r: 16px; --r-sm: 11px;
}
[data-testid="stApp"]{
  background:
    radial-gradient(1100px 720px at 8% -12%, rgba(var(--g1),.22), transparent 62%),
    radial-gradient(900px 620px at 100% 8%, rgba(var(--g2),.10), transparent 60%),
    radial-gradient(1200px 900px at 55% 125%, rgba(var(--g3),.34), transparent 62%),
    linear-gradient(180deg, var(--bg-top) 0%, var(--bg-bottom) 100%) !important;
  background-attachment: fixed !important;
}
[data-testid="stApp"]::before{            /* liquid light: two slow blobs */
  content:""; position:fixed; inset:-25%; pointer-events:none; z-index:0;
  background:
    radial-gradient(32% 26% at 28% 38%, rgba(var(--acc-rgb),.16), transparent 70%),
    radial-gradient(28% 22% at 72% 62%, rgba(var(--g2),.09), transparent 70%),
    radial-gradient(22% 18% at 55% 20%, rgba(var(--g4),.06), transparent 70%);
  filter: blur(46px); animation: af-liquid 34s ease-in-out infinite alternate;
}
[data-testid="stApp"]::after{             /* quant grid + film grain */
  content:""; position:fixed; inset:0; pointer-events:none; z-index:0;
  background-image:
    linear-gradient(rgba(var(--grid),.045) 1px, transparent 1px),
    linear-gradient(90deg, rgba(var(--grid),.045) 1px, transparent 1px);
  background-size: 56px 56px, 56px 56px;
  -webkit-mask-image: radial-gradient(ellipse 80% 70% at 50% 25%, black 30%, transparent 80%);
          mask-image: radial-gradient(ellipse 80% 70% at 50% 25%, black 30%, transparent 80%);
}
@keyframes af-liquid{
  0%{ transform: translate3d(-3%,-2%,0) rotate(0deg) scale(1); }
  50%{ transform: translate3d(2%,1%,0) rotate(5deg) scale(1.06); }
  100%{ transform: translate3d(4%,3%,0) rotate(9deg) scale(1.02); }
}
@media (prefers-reduced-motion: reduce){ [data-testid="stApp"]::before{ animation:none } }
.block-container, [data-testid="stSidebarContent"], [data-testid="stBottom"]{ position:relative; z-index:2; }
[data-testid="stBottom"] > div{ background: transparent !important; }

/* floating frosted panels */
div[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]), .af-panel,
div[data-testid="stExpander"] details, div[data-testid="stForm"], [data-testid="stMetric"]{
  background: linear-gradient(180deg, var(--glass-hi), var(--glass)) !important;
  border: 1px solid var(--edge) !important; border-radius: var(--r) !important;
  -webkit-backdrop-filter: blur(18px) saturate(140%); backdrop-filter: blur(18px) saturate(140%);
  box-shadow: var(--lift) !important;
  transition: transform .35s var(--ease), border-color .35s var(--ease), box-shadow .35s var(--ease);
}
div[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]):hover, .af-panel:hover{
  transform: translateY(-2px); border-color: var(--edge-hi) !important;
  box-shadow: 0 30px 70px -30px rgba(0,0,0,.9), 0 0 0 1px rgba(var(--acc-rgb),.08), 0 2px 0 0 rgba(255,255,255,.03) inset !important;
}
[data-testid="stMetric"]{ padding: .9rem 1rem !important; }
div[data-testid="stPopoverBody"]{ background: rgba(var(--panel-rgb),.92) !important; border:1px solid var(--edge-hi) !important;
  -webkit-backdrop-filter: blur(22px) saturate(150%); backdrop-filter: blur(22px) saturate(150%);
  box-shadow: 0 30px 80px -30px rgba(0,0,0,.95) !important; }

/* glass rail */
section[data-testid="stSidebar"]{ background: var(--glass-rail) !important; border-right: 1px solid var(--edge) !important;
  -webkit-backdrop-filter: blur(20px) saturate(140%); backdrop-filter: blur(20px) saturate(140%); }
section[data-testid="stSidebar"] .stButton > button[kind="primary"]{
  background: linear-gradient(90deg, rgba(var(--acc-rgb),.26), rgba(var(--acc-rgb),.08)) !important;
  box-shadow: inset 2px 0 0 var(--accent-hi), 0 8px 24px -14px rgba(var(--acc-rgb),.6) !important; }

/* floating "Ask anything" button (v3.7.5) */
.st-key-qa_fab{ position:fixed !important; right:28px; bottom:46px; z-index:2147483000; width:auto !important;
  background:none !important; border:0 !important; box-shadow:none !important; padding:0 !important; outline:0 !important; }
.st-key-qa_fab *:not(button):not(button *){ background:none !important; border:0 !important; box-shadow:none !important; outline:0 !important; }
.st-key-qa_fab button{ border-radius:999px !important; padding:.7rem 1.25rem !important; min-height:3rem;
  font-weight:600; letter-spacing:.01em; border:1px solid rgba(255,255,255,.18) !important;
  background: radial-gradient(120% 140% at 30% 20%, var(--accent-hi), var(--accent) 70%) !important; background-color: var(--accent) !important;
  -webkit-backdrop-filter:none !important; backdrop-filter:none !important; opacity:1 !important;
  box-shadow: 0 14px 34px -10px rgba(var(--acc-rgb),.75), 0 0 0 6px rgba(var(--acc-rgb),.12) !important;
  animation: af-fab-glow 3.2s ease-in-out infinite; transition: transform .15s ease; }
.st-key-qa_fab button:hover{ transform: translateY(-2px) scale(1.03); }
@keyframes af-fab-glow{ 0%,100%{ box-shadow:0 14px 34px -10px rgba(var(--acc-rgb),.75), 0 0 0 6px rgba(var(--acc-rgb),.12) }
  50%{ box-shadow:0 18px 40px -10px rgba(var(--acc-rgb),.9), 0 0 0 11px rgba(var(--acc-rgb),.05) } }
@media (prefers-reduced-motion: reduce){ .st-key-qa_fab button{ animation:none } }
@media (max-width: 700px){ .st-key-qa_fab{ right:16px; bottom:18px } }

/* v4.1 tip buttons: gold-to-green pill that reads "Toa KES 20 ☕" */
[class*="st-key-tipbtn_"] button{ border-radius:999px !important; min-height:2.7rem; font-weight:700; letter-spacing:.01em;
  color:#1A1206 !important; border:1px solid rgba(255,230,160,.55) !important;
  background: linear-gradient(100deg, #F7D774 0%, #E9A93A 45%, #3FB27F 100%) !important;
  background-size: 180% 100% !important; animation: af-tip-sheen 6s ease-in-out infinite;
  box-shadow: 0 10px 28px -12px rgba(233,169,58,.85), 0 0 0 4px rgba(247,215,116,.10) !important;
  transition: transform .15s ease, box-shadow .15s ease; }
[class*="st-key-tipbtn_"] button p{ color:#1A1206 !important; font-weight:700 !important; }
[class*="st-key-tipbtn_"] button:hover{ transform: translateY(-2px); box-shadow: 0 16px 34px -12px rgba(233,169,58,1), 0 0 0 6px rgba(63,178,127,.14) !important; }
@keyframes af-tip-sheen{ 0%,100%{ background-position:0% 50% } 50%{ background-position:100% 50% } }
@media (prefers-reduced-motion: reduce){ [class*="st-key-tipbtn_"] button{ animation:none } }
.st-key-tipstrip{ border-radius:16px; padding:.55rem .9rem !important; margin-bottom:1rem;
  border:1px solid rgba(247,215,116,.28) !important;
  background: linear-gradient(100deg, rgba(247,215,116,.10), rgba(63,178,127,.08) 60%, rgba(91,143,209,.08)) !important;
  box-shadow: 0 14px 40px -26px rgba(233,169,58,.6); }

/* v4.1 Toa chai page: large banknote art floating slowly over the market charts */
[data-testid="stElementContainer"]:has(.af-note-bg){ height:0; margin:0; }
.af-note-bg{ position:fixed; inset:-6% -4%; z-index:-1; pointer-events:none;
  background: url("/app/static/toa_chai_note.svg") center 42% / cover no-repeat;
  opacity:.20; filter: saturate(115%) drop-shadow(0 30px 60px rgba(0,0,0,.45));
  -webkit-mask-image: radial-gradient(120% 90% at 55% 45%, #000 45%, transparent 85%);
  mask-image: radial-gradient(120% 90% at 55% 45%, #000 45%, transparent 85%);
  animation: af-note-float 26s ease-in-out infinite; }
@keyframes af-note-float{ 0%,100%{ transform: translate3d(0,0,0) rotate(0deg) }
  50%{ transform: translate3d(-14px,10px,0) rotate(-.6deg) } }
@media (prefers-reduced-motion: reduce){ .af-note-bg{ animation:none } }

/* floating header bar */
.st-key-topbar{ border:1px solid var(--edge) !important; border-radius: 18px; padding: .55rem .8rem !important; margin-bottom: 1.6rem;
  background: linear-gradient(180deg, rgba(var(--panel-hi-rgb),.55), rgba(var(--panel-rgb),.45));
  -webkit-backdrop-filter: blur(18px) saturate(140%); backdrop-filter: blur(18px) saturate(140%);
  box-shadow: 0 18px 50px -26px rgba(0,0,0,.85), 0 1px 0 0 rgba(255,255,255,.04) inset; }
.af-chip{ background: rgba(var(--rail-rgb),.55) !important; border-color: var(--edge) !important; }

/* inputs, tables, code: translucent */
[data-baseweb="input"], [data-baseweb="select"] > div, [data-baseweb="textarea"], [data-testid="stNumberInputContainer"]{
  background: rgba(var(--rail-rgb),.55) !important; border-color: var(--edge) !important; }
[data-baseweb="input"]:focus-within, [data-baseweb="select"] > div:focus-within, [data-baseweb="textarea"]:focus-within{
  border-color: rgba(var(--acc-rgb),.6) !important; box-shadow: 0 0 0 3px rgba(var(--acc-rgb),.16) !important; }
[data-testid="stDataFrame"], [data-testid="stTable"]{ border:1px solid var(--edge) !important; box-shadow: var(--lift); }
[data-testid="stCode"] pre, pre{ background: rgba(var(--rail-rgb),.7) !important; border-color: var(--edge) !important; }

/* buttons: liquid primary, glass secondary */
button[kind="primary"], button[kind="primaryFormSubmit"]{
  background: linear-gradient(135deg, var(--accent-hi) 0%, var(--accent) 55%, var(--accent-deep) 100%) !important; border: 1px solid rgba(255,255,255,.22) !important;
  box-shadow: 0 10px 28px -12px rgba(var(--acc-rgb),.75), 0 1px 0 0 rgba(255,255,255,.25) inset !important; color: var(--on-accent) !important; }
button[kind="primary"]:hover, button[kind="primaryFormSubmit"]:hover{ filter: brightness(1.08); transform: translateY(-1px); }
button[kind="secondary"], [data-testid="stPopover"] button, [data-testid="stLinkButton"] a{
  background: rgba(var(--panel-rgb),.45) !important; border:1px solid var(--edge) !important;
  -webkit-backdrop-filter: blur(10px); backdrop-filter: blur(10px); }
section[data-testid="stSidebar"] .stButton > button[kind="secondary"]{ background: transparent !important; border:none !important; backdrop-filter:none; }
button[kind="secondary"]:hover, [data-testid="stPopover"] button:hover{ border-color: var(--edge-hi) !important; background: rgba(var(--panel-hi-rgb),.6) !important; }

[data-baseweb="input"] input, [data-baseweb="textarea"] textarea, [data-baseweb="base-input"]{ background: transparent !important; }
/* chat */
[data-testid="stChatInput"]{ background: rgba(var(--panel-rgb),.78) !important; border:1px solid var(--edge-hi) !important; border-radius: 16px !important;
  -webkit-backdrop-filter: blur(20px); backdrop-filter: blur(20px); box-shadow: 0 20px 50px -20px rgba(0,0,0,.9) !important; }
[data-testid="stChatMessage"]{ background: rgba(var(--panel-rgb),.38) !important; border:1px solid var(--edge); border-radius: var(--r); padding: .8rem 1rem; }

/* type accents */
.af-hero h1, .af-page-title h1{
  background: linear-gradient(100deg, var(--ink) 0%, var(--slate) 45%, var(--accent-hi) 100%); -webkit-background-clip: text; background-clip: text;
  -webkit-text-fill-color: transparent; }
[data-testid="stMetricValue"], [data-testid="stDataFrame"] *{ font-variant-numeric: tabular-nums; }

.af-hero-mini{ padding:.9rem 1.1rem; border:1px solid var(--hair); border-radius:14px; background: rgba(var(--panel-rgb),.55);
  backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px); }
/* ---------- moving market background (charts, candles, exchange tape) ---------- */
[data-testid="stElementContainer"]:has(.af-market){ height:0; margin:0; }
.af-market{ position:fixed; inset:0; z-index:-1; pointer-events:none; overflow:hidden; color: rgba(var(--acc-rgb), 1);
  -webkit-mask-image: linear-gradient(180deg, transparent 0%, black 14%, black 86%, transparent 100%);
          mask-image: linear-gradient(180deg, transparent 0%, black 14%, black 86%, transparent 100%); }
.af-mk-row{ position:absolute; left:0; display:flex; width:max-content; will-change: transform;
  animation: af-mk-scroll var(--dur, 160s) linear infinite; }
.af-mk-row svg{ display:block; flex:none; }
.af-mk-line{ opacity:.22 } .af-mk-line2{ opacity:.13 } .af-mk-line3{ opacity:.09 }
.af-mk-candles{ opacity:.10 }
@keyframes af-mk-scroll{ from{ transform: translate3d(0,0,0) } to{ transform: translate3d(-50%,0,0) } }
.af-tape{ position:fixed; left:0; right:0; bottom:0; height:30px; z-index:3; pointer-events:none; overflow:hidden;
  border-top:1px solid var(--hair); background: rgba(var(--rail-rgb), .92); backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px); }
.af-tape .af-mk-row{ top:0; height:30px; align-items:center; --dur: 110s; }
.af-x{ display:inline-flex; align-items:center; gap:.45rem; padding: 0 1.4rem; font: 500 .72rem/1 'JetBrains Mono', ui-monospace, monospace;
  color: var(--muted); white-space:nowrap; letter-spacing:.02em; }
.af-x b{ color: var(--ink); font-weight:600 } .af-x em{ font-style:normal; opacity:.8 }
.af-x i{ width:6px; height:6px; border-radius:50%; background: var(--hair-strong); display:inline-block; }
.af-x i.open{ background: var(--pass); box-shadow: 0 0 8px var(--pass); }
.af-x .st-open{ color: var(--pass) } .af-x .st-closed{ color: var(--muted) }
body:has(.af-tape) .block-container{ padding-bottom: 3.4rem !important; }
body:has(.af-tape) .af-status-float{ bottom: 42px; }
.af-mk-real svg{ width: calc(100vw + 120px) !important; }
.af-mk-real{ animation-name: af-mk-drift; animation-timing-function: ease-in-out; animation-direction: alternate; left:-60px; }
@keyframes af-mk-drift{ from{ transform: translate3d(0,0,0) } to{ transform: translate3d(60px,-6px,0) } }
.af-q{ display:inline-flex; gap:.35rem; align-items:center; margin-left:.4rem; padding-left:.7rem; border-left:1px solid var(--hair); }
.af-q b{ color: var(--ink) } .af-q .up{ color: var(--pass) } .af-q .dn{ color: var(--fail) }
@media (prefers-reduced-motion: reduce){ .af-mk-row{ animation:none } }
@media (max-width: 700px){   /* phone: lighter background, no tape, roomier tap targets */
  .af-mk-row:not(.af-mk-candles){ opacity:.6 } .af-mk-candles, .af-tape{ display:none }
  body:has(.af-tape) .block-container{ padding-bottom: 1.2rem !important; }
  .stButton > button, [data-testid="stFormSubmitButton"] > button{ min-height: 44px; }
}

</style>
"""

JS = ""

LOGO = """<svg width="28" height="28" viewBox="0 0 28 28" xmlns="http://www.w3.org/2000/svg">
<rect x="0.5" y="0.5" width="27" height="27" rx="7" fill="#FFFFFF" fill-opacity=".07" stroke="#FFFFFF" stroke-opacity=".28"/>
<text x="14" y="19.5" text-anchor="middle" font-family="Inter, Segoe UI, sans-serif" font-size="16" font-weight="600" fill="#E6EDF7">&#945;</text>
</svg>"""

APP_NAME = "Streamlit Alpha Factory"
ATTRIBUTION = "Developed by Dreams"



# ---------------------------------------------------------------------------
# Colour themes (Appearance page). Like Slack's preset swatches plus Linear's
# "base + accent" custom option. All are dark so Streamlit's own widgets and
# tables (which follow .streamlit/config.toml) stay readable on every theme.
# ---------------------------------------------------------------------------
def _hex(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgb(h: str) -> str:
    return ",".join(str(c) for c in _hex(h))


def _mix(a: str, b: str, t: float) -> str:
    ra, rb = _hex(a), _hex(b)
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(ra, rb))


def _lum(h: str) -> float:
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _hex(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


# name: (base, accent, glow2, glow4, ink, note)
THEMES: dict[str, dict] = {
    "Midnight Navy": dict(base="#081426", accent="#5B8FD1", glow2="#2896BE", glow4="#9678E6", ink="#E6EDF7",
                          note="Deep institutional navy with steel blue. The default."),
    "Abyss Teal": dict(base="#06161C", accent="#3EC6D8", glow2="#2FB59A", glow4="#4A7FD0", ink="#E3F4F6",
                       note="Ocean-floor teal, calm and cool."),
    "Graphite": dict(base="#0E1013", accent="#A9B4C2", glow2="#6E7A8A", glow4="#8C96A6", ink="#EDEFF2",
                     note="Neutral charcoal and silver. Least colour, most focus."),
    "Emerald Ledger": dict(base="#07150F", accent="#3FBF8A", glow2="#2C9C9A", glow4="#7FBF4A", ink="#E4F3EC",
                           note="Banker's green: easy on the eyes for long sessions."),
    "Aurora Violet": dict(base="#0D0B1E", accent="#9B8CFF", glow2="#5BB0E8", glow4="#E07CC8", ink="#ECEAFB",
                          note="Indigo night with violet light."),
    "Copper Desk": dict(base="#140E0A", accent="#D79A5B", glow2="#B86A3C", glow4="#C9A46A", ink="#F4ECE3",
                        note="Warm walnut and copper, like a trading-floor desk lamp."),
    "Bordeaux": dict(base="#16080D", accent="#D9707F", glow2="#A8506A", glow4="#C98A5A", ink="#F6E9EC",
                     note="Dark wine with rose accents."),
    "Arctic Steel": dict(base="#0B1219", accent="#8FB8DE", glow2="#6FA3B8", glow4="#A0A8D8", ink="#EAF1F8",
                         note="Cold blue-grey, crisp and quiet."),
    "Obsidian Gold": dict(base="#0A0A0C", accent="#D4B25A", glow2="#9C8240", glow4="#C9C2A0", ink="#F3EFE4",
                          note="Near-black with gold leaf. The most luxurious."),
    "Solar Slate": dict(base="#04232B", accent="#2AA198", glow2="#268BD2", glow4="#B58900", ink="#EAF0EE",
                        note="Inspired by the Solarized dark palette that many coders use."),
}
DEFAULT_THEME = "Midnight Navy"


def theme_vars(name: str = DEFAULT_THEME, accent: str | None = None) -> str:
    t = dict(THEMES.get(name) or THEMES[DEFAULT_THEME])
    if accent:
        t["accent"] = accent
    base, acc, ink = t["base"], t["accent"], t["ink"]
    panel, panel_hi, rail = _mix(base, acc, .10), _mix(base, acc, .18), _mix(base, "#000000", .15)
    on_acc = "#0B0F14" if _lum(acc) > 0.45 else "#FFFFFF"
    v = {
        "--surface": base, "--panel": panel, "--rail": rail, "--ink": ink, "--slate": _mix(ink, acc, .25),
        "--muted": _mix(ink, base, .42), "--accent": acc, "--accent-hi": _mix(acc, "#FFFFFF", .22),
        "--accent-deep": _mix(acc, "#000000", .22), "--ice": _mix(base, acc, .28), "--ice-soft": _mix(base, acc, .16),
        "--hair": _mix(base, ink, .12), "--hair-strong": _mix(base, ink, .2), "--on-accent": on_acc,
        "--bg-top": _mix(base, acc, .05), "--bg-bottom": _mix(base, "#000000", .35),
        "--acc-rgb": _rgb(acc), "--g1": _rgb(acc), "--g2": _rgb(t["glow2"]), "--g3": _rgb(_mix(acc, base, .45)),
        "--g4": _rgb(t["glow4"]), "--grid": _rgb(_mix(ink, acc, .4)),
        "--panel-rgb": _rgb(panel), "--panel-hi-rgb": _rgb(panel_hi), "--rail-rgb": _rgb(rail),
    }
    body = "".join(f"{k}:{val};" for k, val in v.items())
    return (f"<style>:root{{{body}}}"
            "[data-testid='stProgress'] div[role='progressbar'] > div > div{background: var(--accent) !important}"
            "label[data-baseweb='checkbox'] > div:first-child{border-color: var(--accent) !important}"
            "a, a:visited{color: var(--accent-hi)}</style>")


def swatch(name: str, selected: bool = False) -> str:
    t = THEMES[name]
    base, acc = t["base"], t["accent"]
    ring = f"box-shadow:0 0 0 2px {acc};" if selected else ""
    return (f'<div style="border-radius:14px;height:64px;{ring}border:1px solid rgba(255,255,255,.08);'
            f'background:radial-gradient(120% 90% at 15% 0%, {_mix(base, acc, .35)}, {base} 60%),{base};'
            f'position:relative;overflow:hidden">'
            f'<span style="position:absolute;left:12px;bottom:10px;width:42px;height:8px;border-radius:6px;background:{acc}"></span>'
            f'<span style="position:absolute;left:60px;bottom:10px;width:22px;height:8px;border-radius:6px;background:{t["ink"]};opacity:.7"></span>'
            f'<span style="position:absolute;right:10px;top:10px;width:14px;height:14px;border-radius:50%;background:{t["glow2"]};opacity:.8"></span>'
            f'</div>')


def inject(name: str = DEFAULT_THEME, accent: str | None = None) -> None:
    st.html(CSS + theme_vars(name, accent))


def logo_uri() -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(LOGO.encode()).decode()


def brand() -> str:
    return f'<div class="af-brand"><img src="{logo_uri()}" width="28" height="28" alt=""><span>{APP_NAME}</span></div>'


def rail_brand(version: str) -> str:
    return (f'<div class="af-rail-brand"><img src="{logo_uri()}" width="28" height="28" alt="">'
            f'<div><b>{APP_NAME}</b><small>v{html.escape(version)}</small></div></div>')


def rail_group(title: str) -> None:
    st.markdown(f'<div class="af-rail-group">{html.escape(title)}</div>', unsafe_allow_html=True)


def footer(version: str) -> None:
    st.markdown(f'<div class="af-footer"><span>{APP_NAME} · v{html.escape(version)}</span>'
                f'<span>{ATTRIBUTION}</span></div>', unsafe_allow_html=True)


def chips(items: list[tuple[str, str]], align: str = "end") -> str:
    """items: (dot_class, text). dot_class in live|warn|bad|demo|''."""
    inner = "".join(f'<span class="af-chip"><span class="af-dot {c}"></span>{html.escape(t)}</span>' for c, t in items)
    return f'<div class="af-chips" style="justify-content:flex-{align}">{inner}</div>'


def page_title(title: str, subtitle: str = "") -> None:
    sub = f"<p>{html.escape(subtitle)}</p>" if subtitle else ""
    st.markdown(f'<div class="af-page-title"><h1>{html.escape(title)}</h1>{sub}</div>', unsafe_allow_html=True)


def section(title: str) -> None:
    st.markdown(f'<div class="af-section-title">{html.escape(title)}</div>', unsafe_allow_html=True)


def wave_svg(seed: int = 7) -> str:
    """A calm, PnL-like signal line for the hero (deterministic, no data)."""
    pts, y = [], 120.0
    for i in range(0, 121):
        x = i * 9.2
        y += math.sin(i / 6.0 + seed) * 2.4 + math.sin(i / 2.3) * 1.1 - 0.55
        pts.append(f"{x:.1f},{max(20, min(200, y)):.1f}")
    d = "M" + " L".join(pts)
    return (f'<svg class="af-wave" viewBox="0 0 1110 240" fill="none" xmlns="http://www.w3.org/2000/svg">'
            f'<defs><linearGradient id="wv" x1="0" x2="1"><stop stop-color="#2F7BFF" stop-opacity="0"/>'
            f'<stop offset=".5" stop-color="#3EE0FF"/><stop offset="1" stop-color="#2F7BFF" stop-opacity="0"/></linearGradient>'
            f'<filter id="wg"><feGaussianBlur stdDeviation="3"/></filter></defs>'
            f'<path d="{d}" stroke="url(#wv)" stroke-width="5" filter="url(#wg)" opacity=".55"/>'
            f'<path d="{d}" stroke="url(#wv)" stroke-width="1.6"/></svg>')


def sparkline(values: list[float], width: int = 130, height: int = 30) -> str:
    if len(values) < 3:
        return ""
    step = max(1, len(values) // 60)
    v = values[::step]
    lo, hi = min(v), max(v)
    rng = (hi - lo) or 1.0
    pts = " ".join(f"{i * width / (len(v) - 1):.1f},{height - 2 - (x - lo) / rng * (height - 4):.1f}" for i, x in enumerate(v))
    color = PALETTE["pass_"] if v[-1] >= v[0] else PALETTE["fail"]
    return (f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
            f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.6" stroke-linejoin="round"/></svg>')


def verdict_pill(v: str) -> str:
    cls = "pass" if v.startswith("PASS") else ("fail" if v == "FAIL" else "neutral")
    return f'<span class="af-pill {cls}">{html.escape(v or "—")}</span>'


# ----------------------------------------------------------------------------------------------- market layer
from .market import EXCHANGES, exchange_status  # noqa: E402,F401  (re-exported)


def _periodic_walk(seed: int, n: int, vol: float) -> list[float]:
    """Random walk forced to end where it starts, so a scrolled copy joins seamlessly. Values scaled to 0..1."""
    rnd = random.Random(seed)
    y, ys = 0.0, []
    for _ in range(n):
        y += rnd.gauss(0, vol) + 0.15 * vol * math.sin(len(ys) / 23)
        ys.append(y)
    drift = (ys[-1] - ys[0]) / (n - 1)
    ys = [v - drift * i for i, v in enumerate(ys)]
    lo, hi = min(ys), max(ys)
    return [(v - lo) / ((hi - lo) or 1) for v in ys]


def _chart_svg(seed: int, cls: str, w: int = 1600, h: int = 220, n: int = 320) -> str:
    ys = _periodic_walk(seed, n, 1.0)
    pts = [(i * w / (n - 1), 12 + (1 - v) * (h - 24)) for i, v in enumerate(ys)]
    line = "M" + " L".join(f"{x:.0f},{y:.0f}" for x, y in pts)
    gid = f"afmg{seed}"
    return (f'<svg class="{cls}" width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none">'
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0" stop-color="currentColor" stop-opacity=".55"/>'
            f'<stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient></defs>'
            f'<path d="{line} L{w},{h} L0,{h} Z" fill="url(#{gid})" opacity=".35"/>'
            f'<path d="{line}" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>')


def _candles_svg(seed: int, w: int = 1600, h: int = 120, n: int = 100) -> str:
    rnd = random.Random(seed)
    ys = _periodic_walk(seed + 1, n + 1, 1.0)
    step = w / n
    parts = []
    for i in range(n):
        o, c = ys[i], ys[i + 1]
        hi, lo = max(o, c) + rnd.random() * 0.06, min(o, c) - rnd.random() * 0.06
        y = lambda v: 8 + (1 - v) * (h - 16)  # noqa: E731
        x = i * step + step / 2
        col = "var(--pass)" if c >= o else "var(--fail)"
        top, bot = y(max(o, c)), y(min(o, c))
        parts.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{y(hi):.1f}" y2="{y(lo):.1f}" stroke="{col}" stroke-width="1"/>'
                     f'<rect x="{x - step * 0.3:.1f}" y="{top:.1f}" width="{step * 0.6:.1f}" '
                     f'height="{max(1.5, bot - top):.1f}" fill="{col}"/>')
    return f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}">{"".join(parts)}</svg>'


def _series_svg(values: list[float], cls: str, label: str, gid: str, w: int = 1600, h: int = 220) -> str:
    lo, hi = min(values), max(values)
    rng = (hi - lo) or 1.0
    n = len(values)
    pts = [(i * w / (n - 1), 14 + (1 - (v - lo) / rng) * (h - 28)) for i, v in enumerate(values)]
    line = "M" + " L".join(f"{x:.0f},{y:.0f}" for x, y in pts)
    chg = values[-1] / values[0] - 1 if values[0] else 0
    lab = f"{html.escape(label)} · 1Y {chg:+.1%}"
    return (f'<svg class="{cls}" width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none" preserveAspectRatio="none">'
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0" stop-color="currentColor" stop-opacity=".55"/>'
            f'<stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient></defs>'
            f'<path d="{line} L{w},{h} L0,{h} Z" fill="url(#{gid})" opacity=".35"/>'
            f'<path d="{line}" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>'
            f'<text x="{w * 0.9:.0f}" y="{max(12, pts[int(n * 0.9)][1] - 10):.0f}" text-anchor="end" fill="currentColor" '
            f'font-family="JetBrains Mono, monospace" font-size="13" opacity=".9">{lab}</text></svg>')


def _ohlc_svg(rows: list, w: int = 1600, h: int = 120) -> str:
    lo = min(r[2] for r in rows)
    hi = max(r[1] for r in rows)
    rng = (hi - lo) or 1.0
    step = w / len(rows)
    y = lambda v: 8 + (1 - (v - lo) / rng) * (h - 16)  # noqa: E731
    parts = []
    for i, (o, hh, ll, c) in enumerate(rows):
        x = i * step + step / 2
        col = "var(--pass)" if c >= o else "var(--fail)"
        top, bot = y(max(o, c)), y(min(o, c))
        parts.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{y(hh):.1f}" y2="{y(ll):.1f}" stroke="{col}" stroke-width="1"/>'
                     f'<rect x="{x - step * 0.3:.1f}" y="{top:.1f}" width="{step * 0.6:.1f}" '
                     f'height="{max(1.5, bot - top):.1f}" fill="{col}"/>')
    return f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" preserveAspectRatio="none">{"".join(parts)}</svg>'


def _tape_item(e: dict) -> str:
    q = e.get("quote")
    quote = ""
    if q and q.get("price"):
        chg = q.get("change")
        cls = "" if chg is None else ("up" if chg >= 0 else "dn")
        arrow = "" if chg is None else ("▲" if chg >= 0 else "▼")
        quote = (f'<span class="af-q">{html.escape(q["name"])} <b>{q["price"]:,.2f}</b>'
                 f'<span class="{cls}">{arrow}{"" if chg is None else f"{abs(chg):.2%}"}</span></span>')
    return (f'<span class="af-x"><i class="{"open" if e["open"] else ""}"></i><b>{e["code"]}</b>'
            f'<em>{html.escape(e["city"])} {e["local"]}</em>'
            f'<span class="{"st-open" if e["open"] else "st-closed"}">{"open" if e["open"] else "closed"}</span>'
            f'{quote}</span>')


def market_layer(now_utc: datetime | None = None, data: dict | None = None) -> str:
    """Background: index lines and candles plus a tape of world exchanges with real local time, open/closed state
    (regular hours) and, once quotes have loaded, each benchmark index's level and daily move (Yahoo Finance,
    usually ~15 minutes delayed). Without quotes (offline, first seconds) it falls back to generated shapes."""
    from .market import CHART_CODES, INDEXES, tape_rows
    data = data or {}
    series = data.get("series") or {}
    names = [INDEXES[c][1] for c in CHART_CODES]
    real = [(n, series[n]) for n in names if len(series.get(n) or []) > 20]
    if real:
        tops = ["12%", "38%", "64%"]
        cls = ["af-mk-line2", "af-mk-line", "af-mk-line3"]
        html_rows = "".join(
            f'<div class="af-mk-row af-mk-real" style="top:{tops[i]};--dur:{38 + 11 * i}s">'
            f'{_series_svg(vals, cls[i], name, f"afmr{i}", w=1700)}</div>'
            for i, (name, vals) in enumerate(real[:3]))
    else:
        rows = [("12%", "170s", _chart_svg(11, "af-mk-line2")), ("38%", "120s", _chart_svg(23, "af-mk-line")),
                ("64%", "230s", _chart_svg(37, "af-mk-line3"))]
        html_rows = "".join(f'<div class="af-mk-row" style="top:{top};--dur:{dur}">{svg}{svg}</div>'
                            for top, dur, svg in rows)
    cd = data.get("candles") or []
    if len(cd) > 20:
        html_rows += (f'<div class="af-mk-row af-mk-real af-mk-candles" style="bottom:9%;--dur:52s">'
                      f'{_ohlc_svg(cd, w=1700)}</div>')
    else:
        candles = _candles_svg(5)
        html_rows += f'<div class="af-mk-row af-mk-candles" style="bottom:9%;--dur:260s">{candles}{candles}</div>'
    items = "".join(_tape_item(e) for e in tape_rows(now_utc, data))
    if data.get("quotes"):
        when = datetime.fromtimestamp(data.get("fetched", 0)).strftime("%H:%M")
        items += f'<span class="af-x"><em>Index levels: Yahoo Finance, delayed · updated {when}</em></span>'
    tape = f'<div class="af-tape"><div class="af-mk-row">{items}{items}</div></div>'
    return f'<div class="af-market" aria-hidden="true">{html_rows}</div>{tape}'
