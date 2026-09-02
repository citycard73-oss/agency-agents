"""Self-contained HTML dashboard rendered from the collected readings.

No build step and no CDN: charts are inline SVG generated here, so the file
opens from disk on a phone or a laptop and keeps working offline.
"""

from __future__ import annotations

import html
import json
import time
from typing import Any, Sequence

from .panel import Panel
from .storage import Storage

W, H = 720, 180           # chart viewBox
MAX_BAR = 56              # a single day should read as a bar, not a slab
PAD_L, PAD_R, PAD_T, PAD_B = 44, 12, 14, 24

SEVERITY_LABEL = {"critical": "критично", "warning": "внимание", "info": "норма"}

STYLE = """
:root {
  color-scheme: light;
  --plane: #f9f9f7; --surface: #fcfcfb;
  --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --axis: #c3c2b7; --border: rgba(11,11,11,0.10);
  --series: #2a78d6; --band: rgba(42,120,214,0.07);
  --good: #0ca30c; --warning: #fab219; --critical: #d03b3b;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --plane: #0d0d0d; --surface: #1a1a19;
    --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --axis: #383835; --border: rgba(255,255,255,0.10);
    --series: #3987e5; --band: rgba(57,135,229,0.10);
  }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 24px 16px 48px; background: var(--plane); color: var(--ink);
       font: 14px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
.wrap { max-width: 880px; margin: 0 auto; }
h1 { font-size: 20px; margin: 0 0 4px; }
h2 { font-size: 16px; margin: 0; }
.sub { color: var(--ink-2); margin: 0 0 20px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 24px; }
.tile, .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
.tile .k { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .04em; }
.tile .v { font-size: 26px; margin-top: 4px; }
.tile .u { font-size: 14px; color: var(--ink-2); }
.card { margin-bottom: 16px; }
.card header { display: flex; flex-wrap: wrap; gap: 8px; align-items: baseline; justify-content: space-between; margin-bottom: 4px; }
.meta { color: var(--muted); font-size: 12px; }
.now { display: flex; flex-wrap: wrap; gap: 16px; margin: 10px 0 14px; }
.now div { font-variant-numeric: tabular-nums; }
.now span { color: var(--muted); font-size: 12px; display: block; }
.chart { margin-top: 14px; position: relative; }
.chart h3 { font-size: 13px; font-weight: 600; color: var(--ink-2); margin: 0 0 2px; }
svg { width: 100%; height: auto; display: block; overflow: visible; }
.grid line { stroke: var(--grid); stroke-width: 1; }
.axis text { fill: var(--muted); font-size: 10px; font-variant-numeric: tabular-nums; }
.series { fill: none; stroke: var(--series); stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.limit { stroke: var(--critical); stroke-width: 1; stroke-dasharray: 4 4; opacity: .7; }
.bar { fill: var(--series); }
.dot { fill: var(--series); stroke: var(--surface); stroke-width: 2; opacity: 0; }
.cross { stroke: var(--axis); stroke-width: 1; opacity: 0; }
.tip { position: absolute; pointer-events: none; background: var(--surface); color: var(--ink);
       border: 1px solid var(--border); border-radius: 8px; padding: 6px 8px; font-size: 12px;
       font-variant-numeric: tabular-nums; box-shadow: 0 2px 8px rgba(0,0,0,.14); opacity: 0;
       transition: opacity .1s; white-space: nowrap; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border); font-size: 13px; }
th { color: var(--muted); font-weight: 600; font-size: 12px; }
.sev { display: inline-flex; align-items: center; gap: 6px; }
.sev i { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.sev.critical i { background: var(--critical); } .sev.warning i { background: var(--warning); }
.sev.info i { background: var(--good); }
.empty { color: var(--muted); padding: 8px 0; }
footer { color: var(--muted); font-size: 12px; margin-top: 24px; }
"""

SCRIPT = """
document.querySelectorAll('.chart').forEach(function (chart) {
  var svg = chart.querySelector('svg');
  var tip = chart.querySelector('.tip');
  if (!svg || !tip) return;
  var pts = JSON.parse(svg.dataset.points || '[]');
  if (!pts.length) return;
  var dot = svg.querySelector('.dot');
  var cross = svg.querySelector('.cross');
  var box = svg.viewBox.baseVal;

  function show(event) {
    var rect = svg.getBoundingClientRect();
    var x = (event.clientX - rect.left) / rect.width * box.width;
    var best = pts[0], dist = Infinity;
    pts.forEach(function (p) {
      var d = Math.abs(p.x - x);
      if (d < dist) { dist = d; best = p; }
    });
    if (dot) { dot.setAttribute('cx', best.x); dot.setAttribute('cy', best.y); dot.style.opacity = 1; }
    if (cross) { cross.setAttribute('x1', best.x); cross.setAttribute('x2', best.x); cross.style.opacity = .8; }
    var left = best.x / box.width * rect.width;
    tip.style.left = Math.min(Math.max(left, 8), rect.width - 8) + 'px';
    tip.style.transform = 'translate(-50%, -110%)';
    tip.style.top = (best.y / box.height * rect.height) + 'px';
    tip.textContent = best.label;
    tip.style.opacity = 1;
  }
  function hide() {
    tip.style.opacity = 0;
    if (dot) dot.style.opacity = 0;
    if (cross) cross.style.opacity = 0;
  }
  svg.addEventListener('mousemove', show);
  svg.addEventListener('touchstart', function (e) { show(e.touches[0]); }, { passive: true });
  svg.addEventListener('touchmove', function (e) { show(e.touches[0]); }, { passive: true });
  svg.addEventListener('mouseleave', hide);
  svg.addEventListener('touchend', hide);
});
"""


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def fmt(value: Any, unit: str = "", digits: int = 1) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}{unit}"


def tick_digits(span: float) -> int:
    """Enough decimals that four ticks over this span read as four values."""
    if span >= 40:
        return 0
    if span >= 4:
        return 1
    return 2


def time_format(span_seconds: int) -> str:
    """Minutes for a short window, dates once the window covers days."""
    if span_seconds < 36 * 3600:
        return "%H:%M"
    return "%d.%m"


def _bounds(values: Sequence[float], extra: Sequence[float] = ()) -> tuple[float, float]:
    pool = [v for v in list(values) + list(extra) if v is not None]
    if not pool:
        return 0.0, 1.0
    lo, hi = min(pool), max(pool)
    if lo == hi:  # a perfectly flat series still deserves readable ticks
        pad = max(abs(lo) * 0.02, 1.0)
        return lo - pad, hi + pad
    pad = (hi - lo) * 0.12
    return lo - pad, hi + pad


def line_chart(
    points: Sequence[tuple[int, float]],
    unit: str,
    digits: int = 1,
    limits: Sequence[float] = (),
) -> str:
    """Time series with an optional allowed corridor drawn behind the line."""
    if not points:
        return '<p class="empty">нет данных за период</p>'

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x_lo, x_hi = min(xs), max(xs)
    y_lo, y_hi = _bounds(ys, limits)
    span_x = (x_hi - x_lo) or 1
    span_y = (y_hi - y_lo) or 1

    def px(ts: int) -> float:
        return PAD_L + (ts - x_lo) / span_x * (W - PAD_L - PAD_R)

    def py(value: float) -> float:
        return PAD_T + (y_hi - value) / span_y * (H - PAD_T - PAD_B)

    parts = ['<g class="grid">']
    ticks = [y_lo + span_y * i / 3 for i in range(4)]
    for tick in ticks:
        parts.append(f'<line x1="{PAD_L}" y1="{py(tick):.1f}" x2="{W - PAD_R}" y2="{py(tick):.1f}" />')
    parts.append("</g>")

    if len(limits) == 2 and all(v is not None for v in limits):
        top, bottom = py(max(limits)), py(min(limits))
        parts.append(
            f'<rect x="{PAD_L}" y="{top:.1f}" width="{W - PAD_L - PAD_R}" '
            f'height="{max(bottom - top, 0):.1f}" fill="var(--band)" />'
        )
        for limit in limits:
            parts.append(
                f'<line class="limit" x1="{PAD_L}" y1="{py(limit):.1f}" x2="{W - PAD_R}" y2="{py(limit):.1f}" />'
            )

    digits_axis = tick_digits(span_y)
    parts.append('<g class="axis">')
    for tick in ticks:
        parts.append(
            f'<text x="{PAD_L - 6}" y="{py(tick) + 3:.1f}" text-anchor="end">{tick:.{digits_axis}f}</text>'
        )
    stamp = time_format(x_hi - x_lo)
    seen_labels: set[str] = set()
    for ts in (x_lo, (x_lo + x_hi) // 2, x_hi):
        label = time.strftime(stamp, time.localtime(ts))
        if label in seen_labels:  # a window shorter than the tick resolution
            continue
        seen_labels.add(label)
        anchor = "start" if ts == x_lo else "end" if ts == x_hi else "middle"
        parts.append(f'<text x="{px(ts):.1f}" y="{H - 6}" text-anchor="{anchor}">{label}</text>')
    parts.append("</g>")

    path = " ".join(f"{'M' if i == 0 else 'L'}{px(ts):.1f},{py(value):.1f}" for i, (ts, value) in enumerate(points))
    parts.append(f'<path class="series" d="{path}" />')
    parts.append(f'<line class="cross" x1="0" y1="{PAD_T}" x2="0" y2="{H - PAD_B}" />')
    parts.append('<circle class="dot" r="4" />')

    hover = [
        {
            "x": round(px(ts), 1),
            "y": round(py(value), 1),
            "label": f"{time.strftime('%d.%m %H:%M', time.localtime(ts))} · {value:.{digits}f}{unit}",  # noqa: E501
        }
        for ts, value in points
    ]
    return (
        f'<svg viewBox="0 0 {W} {H}" role="img" data-points=\'{esc(json.dumps(hover, ensure_ascii=False))}\'>'
        + "".join(parts)
        + "</svg><div class=\"tip\"></div>"
    )


def bar_chart(rows: Sequence[tuple[str, float]], unit: str, digits: int = 2) -> str:
    if not rows:
        return '<p class="empty">нет данных за период</p>'

    values = [v for _, v in rows]
    top = max(values) or 1
    gap, count = 2, len(rows)
    width = min((W - PAD_L - PAD_R - gap * (count - 1)) / count, MAX_BAR)
    parts = ['<g class="grid">']
    for i in range(4):
        y = PAD_T + (H - PAD_T - PAD_B) * i / 3
        parts.append(f'<line x1="{PAD_L}" y1="{y:.1f}" x2="{W - PAD_R}" y2="{y:.1f}" />')
    parts.append("</g><g class=\"axis\">")
    for i in range(4):
        y = PAD_T + (H - PAD_T - PAD_B) * i / 3
        parts.append(
            f'<text x="{PAD_L - 6}" y="{y + 3:.1f}" text-anchor="end">'
            f'{top * (3 - i) / 3:.{tick_digits(top)}f}</text>'
        )

    hover = []
    for index, (label, value) in enumerate(rows):
        x = PAD_L + index * (width + gap)
        height = max((value / top) * (H - PAD_T - PAD_B), 1)
        y = H - PAD_B - height
        parts.append(f'<rect class="bar" x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" rx="4" />')
        if count <= 10 or index % max(count // 7, 1) == 0:
            parts.append(
                f'<text x="{x + width / 2:.1f}" y="{H - 6}" text-anchor="middle">{esc(label[5:])}</text>'
            )
        hover.append(
            {"x": round(x + width / 2, 1), "y": round(y, 1), "label": f"{label} · {value:.{digits}f}{unit}"}
        )
    parts.append("</g>")
    parts.append('<circle class="dot" r="4" />')
    return (
        f'<svg viewBox="0 0 {W} {H}" role="img" data-points=\'{esc(json.dumps(hover, ensure_ascii=False))}\'>'
        + "".join(parts)
        + "</svg><div class=\"tip\"></div>"
    )


def _tile(key: str, value: str, unit: str = "") -> str:
    return f'<div class="tile"><div class="k">{esc(key)}</div><div class="v">{esc(value)}<span class="u"> {esc(unit)}</span></div></div>'


def render(
    storage: Storage,
    panel: Panel | None = None,
    since: int | None = None,
    period_label: str = "всё время",
    now: int | None = None,
) -> str:
    """Build the whole page as one HTML string."""
    panel = panel or Panel([])
    now = now or int(time.time())
    devices = storage.devices()

    total_energy = 0.0
    live_power = 0.0
    online = 0
    cards: list[str] = []

    for device in devices:
        device_id, name = device["device_id"], device["name"]
        entry = panel.entry_for(device_id, name)
        limits = panel.limits_for(device_id, name)
        stats = storage.stats(device_id, since=since)
        latest = storage.latest(device_id)
        readings = storage.readings(device_id, since=since)

        if stats.get("energy_delta"):
            total_energy += stats["energy_delta"]
        if latest and latest["power"] is not None and now - latest["ts"] < (limits.offline_after or 600):
            live_power += latest["power"]
            online += 1

        meta = " · ".join(filter(None, [entry.breaker if entry else None, entry.load if entry else None])) if entry else ""
        seen = time.strftime("%d.%m %H:%M", time.localtime(latest["ts"])) if latest else "нет данных"
        relay = "—"
        if latest and latest["switch"] is not None:
            relay = "ВКЛ" if latest["switch"] else "ВЫКЛ"

        voltage_points = [(r["ts"], r["voltage"]) for r in readings if r["voltage"] is not None]
        power_points = [(r["ts"], r["power"]) for r in readings if r["power"] is not None]
        daily = storage.daily_energy(device_id, since=since)

        cards.append(
            f"""<section class="card">
  <header><h2>{esc(panel.label_for(device_id, name))}</h2><span class="meta">{esc(name)}{' · ' + esc(meta) if meta else ''}</span></header>
  <div class="now">
    <div><span>напряжение</span>{esc(fmt(latest['voltage'] if latest else None, ' В'))}</div>
    <div><span>ток</span>{esc(fmt(latest['current'] if latest else None, ' А', 2))}</div>
    <div><span>мощность</span>{esc(fmt(latest['power'] if latest else None, ' Вт', 0))}</div>
    <div><span>счётчик</span>{esc(fmt(latest['energy_total'] if latest else None, ' кВт·ч', 2))}</div>
    <div><span>реле</span>{esc(relay)}</div>
    <div><span>расход за период</span>{esc(fmt(stats.get('energy_delta'), ' кВт·ч', 2))}</div>
    <div><span>последний замер</span>{esc(seen)}</div>
  </div>
  <div class="chart"><h3>Напряжение, В — коридор {esc(fmt(limits.voltage_min, '', 0))}…{esc(fmt(limits.voltage_max, '', 0))} В</h3>{line_chart(voltage_points, ' В', 1, [limits.voltage_min, limits.voltage_max] if limits.voltage_min and limits.voltage_max else [])}</div>
  <div class="chart"><h3>Мощность, Вт</h3>{line_chart(power_points, ' Вт', 0)}</div>
  <div class="chart"><h3>Расход по дням, кВт·ч</h3>{bar_chart(daily, ' кВт·ч')}</div>
</section>"""
        )

    alert_rows = storage.alerts(since=since, limit=50)
    names = {d["device_id"]: d["name"] for d in devices}
    if alert_rows:
        body = "".join(
            f"<tr><td>{esc(time.strftime('%d.%m %H:%M', time.localtime(row['ts'])))}</td>"
            f"<td>{esc(panel.label_for(row['device_id'], names.get(row['device_id'])))}</td>"
            f'<td><span class="sev {esc(row["severity"])}"><i></i>{esc(SEVERITY_LABEL.get(row["severity"], row["severity"]))}</span></td>'
            f"<td>{esc(row['message'])}</td></tr>"
            for row in alert_rows
        )
        alerts_html = f"<table><thead><tr><th>время</th><th>линия</th><th>уровень</th><th>событие</th></tr></thead><tbody>{body}</tbody></table>"
    else:
        alerts_html = '<p class="empty">событий не было</p>'

    active = sum(1 for row in alert_rows if row["severity"] in ("critical", "warning"))
    tiles = "".join(
        [
            _tile("расход за период", f"{total_energy:.2f}", "кВт·ч"),
            _tile("мощность сейчас", f"{live_power:.0f}", "Вт"),
            _tile("счётчиков на связи", f"{online}/{len(devices)}", ""),
            _tile("событий", str(active), "тревог"),
        ]
    )

    generated = time.strftime("%d.%m.%Y %H:%M", time.localtime(now))
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Электрика — потребление и напряжение</title>
<style>{STYLE}</style></head>
<body><div class="wrap">
<h1>Электрика дома</h1>
<p class="sub">Период: {esc(period_label)} · обновлено {esc(generated)}</p>
<div class="tiles">{tiles}</div>
{''.join(cards) if cards else '<p class="empty">Нет устройств. Запусти `tuya-energy devices`.</p>'}
<section class="card"><h2>События</h2>{alerts_html}</section>
<footer>Данные из локальной базы SQLite. Расход считается по разнице показаний счётчика устройства.</footer>
</div><script>{SCRIPT}</script></body></html>"""
