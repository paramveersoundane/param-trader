"""Render a Plotly figure with trading-style navigation.

Wheel zooms time around the cursor, drag pans, every pane's price axis refits to the
visible candles, and a crosshair shows the exact value on the axis.
"""
import json
from string import Template

from plotly.offline import get_plotlyjs_version

DEFAULT_BARS = 150  # candles visible when a chart is first opened

_PAGE = Template("""<!doctype html><html><head><meta charset="utf-8">
<script src="https://cdn.plot.ly/plotly-$version.min.js"></script>
<style>
 html,body{margin:0;background:$bg;color:$fg;font:12px sans-serif;overflow:hidden}
 #bar{display:flex;gap:8px;align-items:center;height:26px}
 #read{flex:1;white-space:nowrap;overflow:hidden;font-variant-numeric:tabular-nums}
 button{background:transparent;color:$fg;border:1px solid $line;border-radius:4px;cursor:pointer;padding:2px 10px}
 #wrap{position:relative;cursor:crosshair}
 #wrap .drag{cursor:crosshair!important}
 .cross{position:absolute;pointer-events:none;display:none;z-index:5}
 #h{height:0;border-top:1px dashed $muted} #v{width:0;border-left:1px dashed $muted}
 .tag{background:$fg;color:$bg;padding:2px 6px;border-radius:2px;white-space:nowrap;font-variant-numeric:tabular-nums}
 #yt{transform:translateY(-50%)} #xt{transform:translateX(-50%)}
</style></head><body>
<div id="bar"><div id="read"></div><button id="latest">Latest</button><button id="all">All</button></div>
<div id="wrap"><div id="chart"></div><div id="h" class="cross"></div><div id="v" class="cross"></div>
<div id="yt" class="cross tag"></div><div id="xt" class="cross tag"></div></div>
<script>
const fig = $figure, KEY = $key, gd = document.getElementById('chart');
const $$ = id => document.getElementById(id);
const n = fig.data[0].x.length;
const clean = s => String(s).replace(/[\\u200b\\u2060\\u2063]/g, '');
const num = (v, d) => v.toLocaleString('en-IN', {minimumFractionDigits:d, maximumFractionDigits:d});

fig.data.forEach(t => { t.hoverinfo = 'skip'; delete t.hovertemplate; });
Object.keys(fig.layout).forEach(k => {
  if (/^xaxis/.test(k)) fig.layout[k].showspikes = false;
  if (/^yaxis/.test(k)) Object.assign(fig.layout[k], {fixedrange:true, side:'right'});
});
Object.assign(fig.layout, {dragmode:'pan', hovermode:false, autosize:true});

function clamp(a, b) {
  const w = Math.min(Math.max(b - a, 15), n + 10);
  const mid = (a + b) / 2;
  a = mid - w / 2;
  a = Math.min(Math.max(a, -5), n + 5 - w);
  return [a, a + w];
}
function yRanges(a, b) {
  const lo = {}, hi = {}, from = Math.max(0, Math.ceil(a)), to = Math.min(n - 1, Math.floor(b));
  gd._fullData.forEach(t => {
    if (t.visible !== true) return;
    const ax = 'yaxis' + (t.yaxis || 'y').slice(1);
    for (let i = from; i <= to; i++) {
      const vals = t.type === 'candlestick' ? [t.low[i], t.high[i]]
                 : t.type === 'bar' ? [0, t.y[i]] : [t.y[i]];
      vals.forEach(v => {
        if (v === null || v === undefined || !isFinite(v)) return;
        if (!(ax in lo) || +v < lo[ax]) lo[ax] = +v;
        if (!(ax in hi) || +v > hi[ax]) hi[ax] = +v;
      });
    }
  });
  const out = {};
  Object.keys(lo).forEach(ax => {
    const pad = (hi[ax] - lo[ax]) * 0.08 || 1;
    out[ax + '.range'] = [lo[ax] === 0 ? 0 : lo[ax] - pad, hi[ax] + pad];
  });
  return out;
}
let busy = false, pending = null;
function show(a, b) {
  pending = clamp(a, b);
  if (busy) return;
  busy = true;
  requestAnimationFrame(async () => {
    const r = pending; pending = null;
    const xs = {};  // panes share time, so every x axis gets the same range
    Object.keys(gd._fullLayout).forEach(k => { if (/^xaxis/.test(k)) xs[k + '.range'] = r.slice(); });
    await Plotly.relayout(gd, Object.assign(xs, yRanges(r[0], r[1])));
    try { sessionStorage.setItem(KEY, JSON.stringify({r, n})); } catch (e) {}
    busy = false;
    if (pending) show(pending[0], pending[1]);
  });
}
const latest = () => show(n - $bars, n + 3);
const range = () => gd._fullLayout.xaxis.range.map(Number);
// Only the first candle of a day carries its date, so look back for it.
function when(i) {
  const x = fig.data[0].x, label = clean(x[i]);
  for (let j = i; j >= 0; j--) {
    const m = clean(x[j]).match(/^(\\d{2} \\w{3}( \\d{4})?|\\d{4}-\\d{2}-\\d{2}) /);
    if (m) return j === i ? label : m[1] + ' ' + label;
  }
  return label;
}
const hide = () => document.querySelectorAll('.cross').forEach(e => e.style.display = 'none');

function readout(i) {
  const parts = [when(i)];
  gd._fullData.forEach(t => {
    if (t.visible !== true) return;
    if (t.type === 'candlestick') {
      if (isFinite(t.close[i]) && t.close[i] !== null)
        parts.push((t.name === 'Price' ? '' : t.name + '  ') + 'O ' + num(+t.open[i], 2) + '  H ' +
          num(+t.high[i], 2) + '  L ' + num(+t.low[i], 2) + '  C ' + num(+t.close[i], 2));
    } else if (t.y[i] !== null && isFinite(t.y[i])) parts.push(t.name + ' ' + num(+t.y[i], t.type === 'bar' ? 0 : 2));
  });
  $$('read').textContent = parts.join('   |   ');
  $$('read').title = parts.join('\\n');
}

gd.addEventListener('mousemove', e => {
  const L = gd._fullLayout, box = gd.getBoundingClientRect();
  const px = e.clientX - box.left, py = e.clientY - box.top, xa = L.xaxis;
  const name = Object.keys(L).find(k => /^yaxis/.test(k) && py >= L[k]._offset && py <= L[k]._offset + L[k]._length);
  if (!name || px < xa._offset || px > xa._offset + xa._length) return hide();
  const ya = L[name], value = ya.p2l(py - ya._offset);
  const i = Math.max(0, Math.min(n - 1, Math.round(xa.p2l(px - xa._offset))));
  const bottom = L._size.t + L._size.h;
  const put = (id, style) => Object.assign($$(id).style, {display:'block'}, style);
  put('h', {left: xa._offset + 'px', width: xa._length + 'px', top: py + 'px'});
  put('v', {left: px + 'px', top: L._size.t + 'px', height: L._size.h + 'px'});
  put('yt', {left: (xa._offset + xa._length) + 'px', top: py + 'px'});
  put('xt', {left: px + 'px', top: bottom + 'px'});
  $$('yt').textContent = num(value, Math.abs(value) > 100000 ? 0 : 2);
  $$('xt').textContent = when(i);
  readout(i);
});
gd.addEventListener('mouseleave', hide);

gd.addEventListener('wheel', e => {
  e.preventDefault(); e.stopPropagation();
  const xa = gd._fullLayout.xaxis, [a, b] = pending || range();
  const frac = Math.max(0, Math.min(1, (e.clientX - gd.getBoundingClientRect().left - xa._offset) / xa._length));
  const step = Math.max(-200, Math.min(200, e.deltaY * (e.deltaMode === 1 ? 33 : 1)));
  const w = (b - a) * Math.exp(step * 0.0015), at = a + frac * (b - a);
  show(at - frac * w, at + (1 - frac) * w);
}, {passive:false, capture:true});

Plotly.newPlot(gd, fig.data, fig.layout, {displaylogo:false, responsive:true, scrollZoom:false,
  doubleClick:false, modeBarButtonsToRemove:['zoom2d','select2d','lasso2d','autoScale2d','resetScale2d','zoomIn2d','zoomOut2d']
}).then(() => {
  let saved = null;
  try { saved = JSON.parse(sessionStorage.getItem(KEY)); } catch (e) {}
  if (saved) {  // keep the person's zoom across reruns; follow new candles if at the right edge
    const shift = saved.r[1] >= saved.n - 1 ? n - saved.n : 0;
    show(saved.r[0] + shift, saved.r[1] + shift);
  } else latest();
  gd.on('plotly_relayout', ev => { if (busy) return;
    const k = Object.keys(ev).find(key => /^xaxis\\d*\\.range\\[0\\]$$/.test(key));
    if (k) show(+ev[k], +ev[k.replace('[0]', '[1]')]);
  });
  gd.on('plotly_doubleclick', latest);
  readout(n - 1);
});
$$('latest').onclick = latest;
$$('all').onclick = () => show(-1, n + 1);
</script></body></html>""")


def chart_html(fig, *, key: str, dark: bool = True, bars: int = DEFAULT_BARS) -> str:
    """Return a standalone page for ``fig``; ``key`` identifies the saved zoom position."""
    bg, fg, line, muted = (
        ("#0e1117", "#e6e9ef", "#3a4050", "#8b93a5") if dark
        else ("#ffffff", "#1f2430", "#c5cad6", "#6b7280")
    )
    fig.update_layout(
        template="plotly_dark" if dark else "plotly_white",
        paper_bgcolor=bg,
        plot_bgcolor=bg,
        margin=dict(l=8, r=80, t=30, b=28),
    )
    fig.update_xaxes(linecolor=line)
    fig.update_yaxes(linecolor=line)

    def safe(value: str) -> str:
        return value.replace("</", "<\\/")

    return _PAGE.substitute(
        version=get_plotlyjs_version(), figure=safe(fig.to_json()), key=safe(json.dumps(key)),
        bg=bg, fg=fg, line=line, muted=muted, bars=int(bars),
    )
