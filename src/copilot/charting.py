"""In-process chart generation — produces PNG bytes from raw data.

Uses matplotlib with a clean, dark-friendly style suitable for Slack.
No Metabase card is created; the PNG is generated entirely in memory.

Supported chart types
---------------------
  line          — time-series trend (one or more series)
  area          — filled line chart (great for volume trends)
  bar           — vertical bar comparison
  horizontal_bar— ranked horizontal bars (good for top-N lists)
  combo         — bar (volume) + line overlay (rate/%) — analytics bread-and-butter
  pie           — composition / share breakdown
  stacked_bar   — segmented vertical bars
  table         — formatted text table rendered as image
  scalar        — single large KPI number with optional delta
  multi_scalar  — grid of KPI cards (2-per-row) — headline summary panel
  heatmap       — hour × weekday call-volume heat matrix
  report        — FULL-PAGE professional report image (dark-theme):
                  dark background, Sarvam-accent KPI boxes at top, data table,
                  alert / observation boxes, branding footer.

Chart spec (dict passed to `render`)
-------------------------------------
  type        : str  (one of the above)
  title       : str
  x_col       : str  — column name for X axis (line/area/bar/combo/stacked_bar)
  y_cols      : list[str] — columns to plot as series / bars
  bar_col     : str  — combo: column to plot as bars (volume)
  line_col    : str  — combo: column to overlay as line (rate/%)
  bar_unit    : str  — combo: unit for bars (e.g. "" for counts)
  line_unit   : str  — combo: unit for line axis (e.g. "%")
  label_col   : str  — column for pie / horizontal_bar labels
  value_col   : str  — column for pie / horizontal_bar values
  series_col  : str  — group-by column for stacked_bar
  unit        : str  — e.g. "%" or "₹" — appended to y-axis labels
  value       : str | float — for scalar charts
  delta       : str | float — optional delta shown below the scalar
  delta_dir   : "up" | "down" | "neutral"
  rows        : list[dict]  — raw data rows
  columns     : list[str]  — column order (for table chart)
  max_slices  : int  — pie: group tail into "Other" (default 8)
  kpis        : list[{label, value, delta, delta_dir, unit}] — for multi_scalar
  hour_col    : str  — heatmap: 0-23 hour column
  day_col     : str  — heatmap: weekday/date column
  value_col   : str  — heatmap: numeric value
"""

from __future__ import annotations

import io
import textwrap
from typing import Any

# Use Agg backend — no display needed, safe in headless servers.
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mticker  # noqa: E402

_SARVAM_BLUE   = "#1A6BFF"
_SARVAM_ORANGE = "#FF6B1A"
_SARVAM_GREEN  = "#1ACC7A"
_SARVAM_RED    = "#FF3B3B"
_SARVAM_PURPLE = "#9B51E0"
_PALETTE = [_SARVAM_BLUE, _SARVAM_ORANGE, _SARVAM_GREEN, _SARVAM_PURPLE, _SARVAM_RED,
            "#FFD600", "#00BCD4", "#E91E63"]

_BG     = "#1E2025"
_PANEL  = "#2A2D35"
_TEXT   = "#E8EAF0"
_GRID   = "#3A3D47"


def _apply_dark_style(fig: plt.Figure, ax: plt.Axes | None = None) -> None:
    fig.patch.set_facecolor(_BG)
    if ax is None:
        return
    ax.set_facecolor(_PANEL)
    ax.tick_params(colors=_TEXT, labelsize=9)
    ax.title.set_color(_TEXT)
    for spine in ax.spines.values():
        spine.set_edgecolor(_GRID)
    ax.xaxis.label.set_color(_TEXT)
    ax.yaxis.label.set_color(_TEXT)
    ax.grid(color=_GRID, linewidth=0.5, linestyle="--", alpha=0.7)


def _to_png(fig: plt.Figure) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def _coerce_number(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


# ── public entry point ────────────────────────────────────────────────────────

def render(spec: dict[str, Any]) -> bytes:
    """Render the chart described by `spec` and return PNG bytes."""
    chart_type = spec.get("type", "bar").lower()
    dispatch = {
        "line":           _line,
        "area":           _area,
        "bar":            _bar,
        "horizontal_bar": _horizontal_bar,
        "combo":          _combo,
        "pie":            _pie,
        "stacked_bar":    _stacked_bar,
        "table":          _table,
        "scalar":         _scalar,
        "multi_scalar":   _multi_scalar,
        "heatmap":        _heatmap,
        "report":         _report,
    }
    fn = dispatch.get(chart_type, _bar)
    return fn(spec)


# ── line chart ────────────────────────────────────────────────────────────────

def _line(spec: dict[str, Any]) -> bytes:
    rows    = spec.get("rows", [])
    x_col   = spec.get("x_col", "")
    y_cols  = spec.get("y_cols") or []
    unit    = spec.get("unit", "")
    title   = spec.get("title", "")

    xs = [str(r.get(x_col, "")) for r in rows]
    fig, ax = plt.subplots(figsize=(10, 4))
    _apply_dark_style(fig, ax)

    for i, col in enumerate(y_cols):
        ys = [_coerce_number(r.get(col)) for r in rows]
        ax.plot(xs, ys, marker="o", markersize=4, linewidth=2,
                color=_PALETTE[i % len(_PALETTE)], label=col)

    _rotate_xticks(ax, xs)
    if unit:
        ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:,.1f}{unit}"))
    ax.set_title(title, fontsize=13, fontweight="bold", pad=10, color=_TEXT)
    if len(y_cols) > 1:
        ax.legend(facecolor=_PANEL, edgecolor=_GRID, labelcolor=_TEXT, fontsize=8)
    fig.tight_layout()
    return _to_png(fig)


# ── area chart (filled line) ─────────────────────────────────────────────────

def _area(spec: dict[str, Any]) -> bytes:
    """Filled-area time-series — great for daily/weekly call volumes."""
    rows   = spec.get("rows", [])
    x_col  = spec.get("x_col", "")
    y_cols = spec.get("y_cols") or []
    unit   = spec.get("unit", "")
    title  = spec.get("title", "")

    xs = [str(r.get(x_col, "")) for r in rows]
    fig, ax = plt.subplots(figsize=(11, 4))
    _apply_dark_style(fig, ax)

    for i, col in enumerate(y_cols):
        ys = [_coerce_number(r.get(col)) for r in rows]
        color = _PALETTE[i % len(_PALETTE)]
        ax.fill_between(range(len(xs)), ys, alpha=0.25, color=color)
        ax.plot(range(len(xs)), ys, marker="o", markersize=3.5, linewidth=2,
                color=color, label=col)

    _rotate_xticks(ax, xs)
    ax.set_xticks(range(len(xs)))
    ax.set_xticklabels(xs,
                       rotation=40 if len(xs) > 10 else (25 if len(xs) > 6 else 0),
                       ha="right" if len(xs) > 6 else "center", fontsize=7)
    if unit:
        ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:,.0f}{unit}"))
    ax.set_title(title, fontsize=13, fontweight="bold", pad=10, color=_TEXT)
    if len(y_cols) > 1:
        ax.legend(facecolor=_PANEL, edgecolor=_GRID, labelcolor=_TEXT, fontsize=8)
    fig.tight_layout()
    return _to_png(fig)


# ── bar chart ─────────────────────────────────────────────────────────────────

def _bar(spec: dict[str, Any]) -> bytes:
    rows   = spec.get("rows", [])
    x_col  = spec.get("x_col", "")
    y_cols = spec.get("y_cols") or []
    unit   = spec.get("unit", "")
    title  = spec.get("title", "")

    xs    = [str(r.get(x_col, "")) for r in rows]
    n     = len(y_cols)
    width = 0.7 / max(n, 1)
    offsets = [(i - (n - 1) / 2) * width for i in range(n)]

    fig, ax = plt.subplots(figsize=(max(8, len(xs) * 0.6 + 2), 4))
    _apply_dark_style(fig, ax)

    import numpy as np
    xpos = np.arange(len(xs))
    for i, col in enumerate(y_cols):
        ys = [_coerce_number(r.get(col)) for r in rows]
        bars = ax.bar(xpos + offsets[i], ys, width=width,
                      color=_PALETTE[i % len(_PALETTE)], label=col, alpha=0.88)
        if len(xs) <= 12:
            for bar, val in zip(bars, ys):
                if val:
                    ax.text(bar.get_x() + bar.get_width() / 2,
                            bar.get_height() + max(ys) * 0.01,
                            f"{val:,.1f}", ha="center", va="bottom",
                            fontsize=7, color=_TEXT)

    ax.set_xticks(xpos)
    ax.set_xticklabels(xs, rotation=30 if len(xs) > 6 else 0,
                       ha="right" if len(xs) > 6 else "center", fontsize=8)
    if unit:
        ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:,.1f}{unit}"))
    ax.set_title(title, fontsize=13, fontweight="bold", pad=10, color=_TEXT)
    if n > 1:
        ax.legend(facecolor=_PANEL, edgecolor=_GRID, labelcolor=_TEXT, fontsize=8)
    fig.tight_layout()
    return _to_png(fig)


# ── horizontal bar ────────────────────────────────────────────────────────────

def _horizontal_bar(spec: dict[str, Any]) -> bytes:
    rows      = spec.get("rows", [])
    label_col = spec.get("label_col", "")
    value_col = spec.get("value_col", "")
    unit      = spec.get("unit", "")
    title     = spec.get("title", "")

    # Sort descending, top 15 max
    rows   = sorted(rows, key=lambda r: _coerce_number(r.get(value_col, 0)), reverse=True)[:15]
    labels = [str(r.get(label_col, "")) for r in rows]
    values = [_coerce_number(r.get(value_col, 0)) for r in rows]
    total  = sum(values) or 1

    n      = len(labels)
    bar_h  = 0.55          # height per bar in inches
    fig_h  = max(3.5, n * bar_h + 1.8)
    fig, ax = plt.subplots(figsize=(10, fig_h))
    _apply_dark_style(fig, ax)

    # Gradient-feel: first bar is full accent, rest slightly muted
    colors = [_PALETTE[i % len(_PALETTE)] for i in range(n)]
    bars   = ax.barh(labels[::-1], values[::-1],
                     color=colors[::-1], alpha=0.90, height=0.62,
                     edgecolor=_GRID, linewidth=0.4)

    max_v = max(values) if values else 1

    for bar, val in zip(bars, values[::-1]):
        pct = val / total * 100
        # Value label inside bar if bar is wide enough, else outside
        label_str = f"{val:,.0f}{unit}  ({pct:.1f}%)"
        inside_threshold = max_v * 0.35
        if val >= inside_threshold:
            ax.text(val - max_v * 0.01, bar.get_y() + bar.get_height() / 2,
                    label_str, va="center", ha="right",
                    fontsize=9.5, fontweight="bold", color=_BG)
        else:
            ax.text(val + max_v * 0.012, bar.get_y() + bar.get_height() / 2,
                    label_str, va="center", ha="left",
                    fontsize=9.5, color=_TEXT)

    ax.set_xlim(0, max_v * 1.22)
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:,.0f}{unit}"))
    ax.tick_params(axis="y", labelsize=10.5, colors=_TEXT)
    ax.tick_params(axis="x", labelsize=9, colors="#718096")
    # Remove x gridlines — value labels are sufficient
    ax.grid(False)
    ax.xaxis.set_visible(False)
    ax.set_title(title, fontsize=14, fontweight="bold", pad=12, color=_TEXT)
    fig.tight_layout(pad=0.6)
    return _to_png(fig)


# ── combo chart (bars = volume, line = rate) ─────────────────────────────────

def _combo(spec: dict[str, Any]) -> bytes:
    """Dual-axis chart: bars for volume metric + line for rate/%.
    Classic analytics view: Total Calls (bars) + Connect % (line).
    """
    rows      = spec.get("rows", [])
    x_col     = spec.get("x_col", "")
    bar_col   = spec.get("bar_col") or (spec.get("y_cols") or [""])[0]
    line_col  = spec.get("line_col") or (spec.get("y_cols") or ["", ""])[-1]
    bar_unit  = spec.get("bar_unit", "")
    line_unit = spec.get("line_unit", "%")
    title     = spec.get("title", "")

    xs     = [str(r.get(x_col, "")) for r in rows]
    bars   = [_coerce_number(r.get(bar_col, 0))  for r in rows]
    lines  = [_coerce_number(r.get(line_col, 0)) for r in rows]

    import numpy as np
    xpos = np.arange(len(xs))
    fig, ax1 = plt.subplots(figsize=(max(9, len(xs) * 0.65 + 2), 4.5))
    _apply_dark_style(fig, ax1)

    # Bars (left axis)
    ax1.bar(xpos, bars, color=_SARVAM_BLUE, alpha=0.75, label=bar_col, width=0.6)
    ax1.set_ylabel(f"{bar_col} {bar_unit}".strip(), color=_SARVAM_BLUE, fontsize=9)
    ax1.tick_params(axis="y", colors=_SARVAM_BLUE)
    if bar_unit:
        ax1.yaxis.set_major_formatter(
            mticker.FuncFormatter(lambda v, _: f"{v:,.0f}{bar_unit}"))

    # Line (right axis)
    ax2 = ax1.twinx()
    ax2.set_facecolor(_PANEL)
    ax2.plot(xpos, lines, color=_SARVAM_ORANGE, marker="o", markersize=5,
             linewidth=2.2, label=line_col, zorder=5)
    ax2.set_ylabel(f"{line_col} {line_unit}".strip(), color=_SARVAM_ORANGE, fontsize=9)
    ax2.tick_params(axis="y", colors=_SARVAM_ORANGE)
    ax2.spines["right"].set_edgecolor(_SARVAM_ORANGE)
    ax2.spines["left"].set_edgecolor(_GRID)
    ax2.spines["top"].set_visible(False)
    ax2.spines["bottom"].set_edgecolor(_GRID)
    if line_unit:
        ax2.yaxis.set_major_formatter(
            mticker.FuncFormatter(lambda v, _: f"{v:,.1f}{line_unit}"))

    # Add value labels on bars if not too many
    if len(xs) <= 14:
        for xp, bv in zip(xpos, bars):
            if bv:
                ax1.text(xp, bv + max(bars) * 0.01, f"{bv:,.0f}",
                         ha="center", va="bottom", fontsize=6.5, color=_TEXT)

    ax1.set_xticks(xpos)
    ax1.set_xticklabels(xs,
                        rotation=35 if len(xs) > 7 else 0,
                        ha="right" if len(xs) > 7 else "center", fontsize=8)
    ax1.set_title(title, fontsize=13, fontweight="bold", pad=10, color=_TEXT)

    # Unified legend
    handles = [
        plt.Rectangle((0, 0), 1, 1, color=_SARVAM_BLUE, alpha=0.75),
        plt.Line2D([0], [0], color=_SARVAM_ORANGE, marker="o", markersize=5, linewidth=2),
    ]
    ax1.legend(handles, [bar_col, line_col],
               facecolor=_PANEL, edgecolor=_GRID, labelcolor=_TEXT, fontsize=8,
               loc="upper left")
    fig.tight_layout()
    return _to_png(fig)


# ── multi_scalar (KPI card grid) ──────────────────────────────────────────────

def _multi_scalar(spec: dict[str, Any]) -> bytes:
    """Render a grid of KPI scorecards — perfect for report headers.

    `kpis` is a list of dicts with keys:
        label     : str   — KPI name
        value     : str   — formatted value (e.g. "45,231" or "68.4%")
        delta     : str   — optional delta (e.g. "+2.1 pts vs yesterday")
        delta_dir : str   — "up" | "down" | "neutral"
        unit      : str   — suffix appended to value label
        color     : str   — "blue"|"green"|"orange"|"red"|"purple"|"teal" (accent)
    """
    import matplotlib.patches as mpatches

    kpis  = spec.get("kpis") or []
    title = spec.get("title", "")

    # Also support building kpis from rows + columns
    if not kpis and spec.get("rows"):
        rows    = spec["rows"]
        columns = spec.get("columns") or list(rows[0].keys()) if rows else []
        for col in columns:
            v = rows[0].get(col, "—") if rows else "—"
            kpis.append({"label": col, "value": str(v)})

    # Layout: 4 per row for 8+, 3 per row for 5-7, 2 per row otherwise
    n_kpis = len(kpis)
    if n_kpis >= 8:
        n_cols = 4
    elif n_kpis >= 5:
        n_cols = 3
    else:
        n_cols = 2
    n_rows_grid = max(1, (n_kpis + n_cols - 1) // n_cols)

    CARD_W = 3.8   # inches per card
    CARD_H = 2.4
    PAD    = 0.12  # gap between cards (inches)
    TITLE_H = 0.55 if title else 0.0

    fig_w = n_cols * CARD_W + (n_cols + 1) * PAD
    fig_h = n_rows_grid * CARD_H + (n_rows_grid + 1) * PAD + TITLE_H
    fig = plt.figure(figsize=(fig_w, fig_h))
    fig.patch.set_facecolor(_BG)

    # Accent palette — assign by position if not specified
    _ACCENT_CYCLE = [
        _SARVAM_BLUE, _SARVAM_GREEN, _SARVAM_ORANGE,
        _SARVAM_PURPLE, _SARVAM_RED, "#00BCD4",
        "#FFD600", "#E91E63",
    ]
    _COLOR_MAP = {
        "blue": _SARVAM_BLUE, "green": _SARVAM_GREEN, "orange": _SARVAM_ORANGE,
        "red": _SARVAM_RED, "purple": _SARVAM_PURPLE, "teal": "#00BCD4",
    }

    if title:
        title_frac = TITLE_H / fig_h
        fig.text(0.5, 1.0 - title_frac * 0.55,
                 title, ha="center", va="top",
                 fontsize=14, fontweight="bold", color=_TEXT)

    for idx, kpi in enumerate(kpis):
        row_i, col_i = divmod(idx, n_cols)

        # Position in figure coords (bottom-left corner of card)
        left   = (PAD + col_i * (CARD_W + PAD)) / fig_w
        bottom = 1.0 - TITLE_H / fig_h - (PAD + (row_i + 1) * (CARD_H + PAD)) / fig_h
        width  = CARD_W / fig_w
        height = CARD_H / fig_h

        ax = fig.add_axes([left, bottom, width, height])
        ax.set_facecolor(_PANEL)
        ax.axis("off")

        lbl   = kpi.get("label", "")
        val   = str(kpi.get("value", "—"))
        delta = kpi.get("delta")
        ddir  = kpi.get("delta_dir", "neutral")
        unit  = kpi.get("unit", "")

        # Accent color: use specified color or cycle
        accent = _COLOR_MAP.get(kpi.get("color", ""), _ACCENT_CYCLE[idx % len(_ACCENT_CYCLE)])

        # Delta colors
        if ddir == "up":
            delta_color = _SARVAM_GREEN
            delta_bg    = "#162B1E"
            arrow       = "▲"
        elif ddir == "down":
            delta_color = _SARVAM_RED
            delta_bg    = "#2B1616"
            arrow       = "▼"
        else:
            delta_color = "#A0AEC0"
            delta_bg    = "#23262F"
            arrow       = "●"

        # ── Colored top accent bar (3px visual weight) ──
        top_bar = mpatches.Rectangle((0, 0.93), 1.0, 0.07,
                                     facecolor=accent, edgecolor="none",
                                     transform=ax.transAxes, zorder=3)
        ax.add_patch(top_bar)

        # ── Label ── (below accent bar)
        ax.text(0.5, 0.88, lbl.upper(),
                ha="center", va="top", transform=ax.transAxes,
                fontsize=8, fontweight="bold", color="#A0AEC0", zorder=4)

        # ── Main value ── (large, accent-colored)
        # Adaptive font size: shrink for long values
        vlen = len(f"{val}{unit}")
        vfont = 30 if vlen <= 6 else (24 if vlen <= 10 else 19)
        ax.text(0.5, 0.64, f"{val}{unit}",
                ha="center", va="center", transform=ax.transAxes,
                fontsize=vfont, fontweight="bold", color=accent, zorder=4)

        # ── Delta pill ──
        if delta:
            # Draw a small pill background for the delta
            pill = mpatches.FancyBboxPatch(
                (0.08, 0.06), 0.84, 0.20,
                boxstyle="round,pad=0.02",
                facecolor=delta_bg, edgecolor=delta_color, linewidth=0.8,
                transform=ax.transAxes, zorder=3,
            )
            ax.add_patch(pill)
            ax.text(0.5, 0.16, f"{arrow}  {delta}",
                    ha="center", va="center", transform=ax.transAxes,
                    fontsize=9.5, fontweight="bold", color=delta_color, zorder=4)

        # ── Card border ──
        for spine in ax.spines.values():
            spine.set_visible(True)
            spine.set_edgecolor(_GRID)
            spine.set_linewidth(0.8)

    return _to_png(fig)


# ── heatmap (hour × day call-volume matrix) ───────────────────────────────────

def _heatmap(spec: dict[str, Any]) -> bytes:
    """Hour-of-day × date heat matrix. Ideal for showing when calls peak.

    Expects rows with `hour_col` (0-23 int) and `day_col` (date string)
    and a numeric `value_col` (call count / connect %).
    """
    import numpy as np

    rows      = spec.get("rows", [])
    hour_col  = spec.get("hour_col", "call_hour")
    day_col   = spec.get("day_col",  "call_date")
    value_col = spec.get("value_col", "")
    title     = spec.get("title", "")
    unit      = spec.get("unit", "")

    # Collect axes
    days  = sorted(set(str(r.get(day_col, "")) for r in rows))
    hours = list(range(24))

    # Build matrix (days × hours)
    matrix = np.zeros((len(days), 24))
    day_idx = {d: i for i, d in enumerate(days)}
    for r in rows:
        d = str(r.get(day_col, ""))
        h = int(_coerce_number(r.get(hour_col, 0)))
        v = _coerce_number(r.get(value_col, 0))
        if d in day_idx and 0 <= h < 24:
            matrix[day_idx[d]][h] += v

    fig_w = max(10, len(hours) * 0.55)
    fig_h = max(3, len(days) * 0.55 + 1.5)
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    fig.patch.set_facecolor(_BG)
    ax.set_facecolor(_BG)

    # Use a blue-tinted colormap on dark background
    cmap = plt.get_cmap("YlOrRd")
    im = ax.imshow(matrix, aspect="auto", cmap=cmap, interpolation="nearest")

    ax.set_xticks(range(24))
    ax.set_xticklabels([f"{h:02d}h" for h in hours], fontsize=7, color=_TEXT)
    ax.set_yticks(range(len(days)))
    ax.set_yticklabels(days, fontsize=7.5, color=_TEXT)
    ax.tick_params(colors=_TEXT)

    # Colorbar
    cbar = fig.colorbar(im, ax=ax, pad=0.02)
    cbar.ax.yaxis.set_tick_params(color=_TEXT)
    cbar.ax.tick_params(colors=_TEXT, labelsize=7)
    if unit:
        cbar.set_label(unit, color=_TEXT, fontsize=8)

    ax.set_title(title, fontsize=13, fontweight="bold", pad=10, color=_TEXT)
    fig.tight_layout()
    return _to_png(fig)


# ── pie chart ─────────────────────────────────────────────────────────────────

def _pie(spec: dict[str, Any]) -> bytes:
    rows       = spec.get("rows", [])
    label_col  = spec.get("label_col", "")
    value_col  = spec.get("value_col", "")
    title      = spec.get("title", "")
    max_slices = int(spec.get("max_slices", 8))

    rows   = sorted(rows, key=lambda r: _coerce_number(r.get(value_col, 0)), reverse=True)
    if len(rows) > max_slices:
        head   = rows[:max_slices - 1]
        tail_v = sum(_coerce_number(r.get(value_col, 0)) for r in rows[max_slices - 1:])
        head.append({label_col: "Other", value_col: tail_v})
        rows = head

    labels = [str(r.get(label_col, "")) for r in rows]
    values = [_coerce_number(r.get(value_col, 0)) for r in rows]
    total  = sum(values) or 1

    fig, ax = plt.subplots(figsize=(7, 5))
    _apply_dark_style(fig, ax)
    ax.set_facecolor(_BG)

    wedges, texts, autotexts = ax.pie(
        values,
        labels=None,
        colors=_PALETTE[:len(values)],
        autopct=lambda p: f"{p:.1f}%" if p > 3 else "",
        startangle=90,
        wedgeprops={"edgecolor": _BG, "linewidth": 1.5},
        pctdistance=0.82,
    )
    for at in autotexts:
        at.set_color(_BG)
        at.set_fontsize(8)
        at.set_fontweight("bold")

    ax.legend(
        wedges, [f"{l} ({v:,.0f})" for l, v in zip(labels, values)],
        loc="lower center", bbox_to_anchor=(0.5, -0.18),
        ncol=min(3, len(labels)),
        facecolor=_PANEL, edgecolor=_GRID, labelcolor=_TEXT, fontsize=8,
    )
    ax.set_title(title, fontsize=13, fontweight="bold", pad=10, color=_TEXT)
    fig.tight_layout()
    return _to_png(fig)


# ── stacked bar ───────────────────────────────────────────────────────────────

def _stacked_bar(spec: dict[str, Any]) -> bytes:
    rows       = spec.get("rows", [])
    x_col      = spec.get("x_col", "")
    series_col = spec.get("series_col", "")
    value_col  = spec.get("value_col", "") or (spec.get("y_cols") or [""])[0]
    unit       = spec.get("unit", "")
    title      = spec.get("title", "")

    # Pivot: xs × series
    xs = list(dict.fromkeys(str(r.get(x_col, "")) for r in rows))
    series = list(dict.fromkeys(str(r.get(series_col, "")) for r in rows))
    pivot: dict[str, dict[str, float]] = {s: {x: 0.0 for x in xs} for s in series}
    for r in rows:
        pivot[str(r.get(series_col, ""))][str(r.get(x_col, ""))] += _coerce_number(r.get(value_col, 0))

    import numpy as np
    xpos    = np.arange(len(xs))
    bottoms = np.zeros(len(xs))
    fig, ax = plt.subplots(figsize=(max(8, len(xs) * 0.7), 4))
    _apply_dark_style(fig, ax)

    for i, s in enumerate(series):
        ys = [pivot[s][x] for x in xs]
        ax.bar(xpos, ys, bottom=bottoms, label=s,
               color=_PALETTE[i % len(_PALETTE)], alpha=0.88)
        bottoms += np.array(ys)

    ax.set_xticks(xpos)
    ax.set_xticklabels(xs, rotation=30 if len(xs) > 6 else 0,
                       ha="right" if len(xs) > 6 else "center", fontsize=8)
    if unit:
        ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"{v:,.1f}{unit}"))
    ax.set_title(title, fontsize=13, fontweight="bold", pad=10, color=_TEXT)
    ax.legend(facecolor=_PANEL, edgecolor=_GRID, labelcolor=_TEXT, fontsize=8,
              loc="upper right")
    fig.tight_layout()
    return _to_png(fig)


# ── table ─────────────────────────────────────────────────────────────────────

def _table(spec: dict[str, Any]) -> bytes:
    rows    = spec.get("rows", [])[:30]           # cap at 30 rows
    columns = spec.get("columns") or (list(rows[0].keys()) if rows else [])
    title   = spec.get("title", "")

    def _fmt(v: Any) -> str:
        if v is None or str(v).strip() == "":
            return "—"
        return textwrap.shorten(str(v), 32, placeholder="…")

    cell_data = [[_fmt(r.get(c)) for c in columns] for r in rows]

    # Detect numeric columns for right-alignment
    def _is_numeric_col(col_idx: int) -> bool:
        sample = [row[col_idx] for row in cell_data if row[col_idx] != "—"][:5]
        if not sample:
            return False
        hits = 0
        for v in sample:
            try:
                float(v.replace(",", "").replace("%", ""))
                hits += 1
            except ValueError:
                pass
        return hits >= max(1, len(sample) // 2)

    numeric_cols = {j for j in range(len(columns)) if _is_numeric_col(j)}

    # Adaptive sizing: wider for fewer columns, taller rows for readability
    n_cols = len(columns)
    n_rows = len(rows)
    col_w  = max(1.5, min(2.8, 18.0 / max(n_cols, 1)))
    fig_w  = min(20, max(7, n_cols * col_w + 0.5))
    row_h  = 0.46                               # inches per data row
    title_h = 0.55 if title else 0.0
    fig_h  = max(3.0, n_rows * row_h + 0.9 + title_h)

    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    fig.patch.set_facecolor(_BG)
    ax.set_facecolor(_BG)
    ax.axis("off")

    tbl = ax.table(
        cellText=cell_data,
        colLabels=columns,
        cellLoc="center",
        loc="center",
        bbox=[0, 0, 1, 1],
    )
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(10)
    tbl.scale(1, 1.9)                           # taller rows → easier to read

    # ── Header row: Sarvam Blue background, bold white text ──────────
    for j in range(n_cols):
        cell = tbl[0, j]
        cell.set_facecolor(_SARVAM_BLUE)
        cell.set_text_props(color="#FFFFFF", fontweight="bold", fontsize=10)
        cell.set_edgecolor(_GRID)
        # Right-align numeric headers
        if j in numeric_cols:
            cell.get_text().set_ha("right")
            cell.PAD = 0.04

    # ── Data rows: alternating with strong contrast ───────────────────
    EVEN_BG = "#2A2D35"   # _PANEL
    ODD_BG  = "#1E2229"   # noticeably darker than _BG
    for i in range(1, n_rows + 1):
        row_bg = EVEN_BG if i % 2 == 0 else ODD_BG
        for j in range(n_cols):
            cell = tbl[i, j]
            cell.set_facecolor(row_bg)
            cell.set_edgecolor(_GRID)
            # Use brighter text for numeric, muted for "—"
            val = cell_data[i - 1][j]
            if val == "—":
                cell.set_text_props(color="#4A5568", fontsize=10)
            elif j in numeric_cols:
                cell.set_text_props(color="#E2E8F0", fontsize=10)
                cell.get_text().set_ha("right")
                cell.PAD = 0.04
            else:
                cell.set_text_props(color=_TEXT, fontsize=10)

    if title:
        ax.set_title(title, fontsize=13, fontweight="bold", color=_TEXT, pad=10)
    fig.tight_layout(pad=0.4)
    return _to_png(fig)


# ── scalar (single KPI) ───────────────────────────────────────────────────────

def _scalar(spec: dict[str, Any]) -> bytes:
    title     = spec.get("title", "")
    value     = spec.get("value", "—")
    delta     = spec.get("delta")
    delta_dir = spec.get("delta_dir", "neutral")

    delta_color = {"up": _SARVAM_GREEN, "down": _SARVAM_RED}.get(delta_dir, _TEXT)

    fig, ax = plt.subplots(figsize=(4, 2.5))
    _apply_dark_style(fig, ax)
    ax.axis("off")

    ax.text(0.5, 0.62, str(value), ha="center", va="center",
            fontsize=38, fontweight="bold", color=_SARVAM_BLUE, transform=ax.transAxes)
    if title:
        ax.text(0.5, 0.88, title, ha="center", va="center",
                fontsize=11, color=_TEXT, transform=ax.transAxes)
    if delta is not None:
        arrow = "▲" if delta_dir == "up" else ("▼" if delta_dir == "down" else "")
        ax.text(0.5, 0.28, f"{arrow} {delta}", ha="center", va="center",
                fontsize=13, color=delta_color, transform=ax.transAxes)

    fig.tight_layout()
    return _to_png(fig)


# ── full-page report (dark-theme) ────────────────────────────────────────────

# Secondary / muted text colours (reuse module-level _BG / _PANEL / _TEXT / _GRID for main bg)
_R_TEXT_MID  = "#A0AEC0"   # secondary labels, date range
_R_TEXT_LITE = "#718096"   # captions, footer

# KPI card: dark-tinted background + Sarvam-brand accent colour
_KPI_COLORS: dict[str, tuple[str, str]] = {
    "blue":   ("#1A2540", _SARVAM_BLUE),    # bg, accent
    "green":  ("#1A2F25", _SARVAM_GREEN),
    "orange": ("#2F2010", _SARVAM_ORANGE),
    "red":    ("#2F1A1A", _SARVAM_RED),
    "purple": ("#251A3F", _SARVAM_PURPLE),
    "teal":   ("#1A2F2F", "#00BCD4"),
    "gray":   ("#23262F", "#A0AEC0"),
}

# Observation / alert boxes: dark bg + bright border + bright readable text
_ALERT_COLORS: dict[str, tuple[str, str, str]] = {
    "error":   ("#2F1A1A", _SARVAM_RED,    "#FF8080"),   # bg, border, text
    "warning": ("#2F2010", _SARVAM_ORANGE, "#FFB380"),
    "info":    ("#1A2533", _SARVAM_BLUE,   "#80AAFF"),
    "success": ("#1A2F25", _SARVAM_GREEN,  "#80E8B0"),
}


def _report(spec: dict[str, Any]) -> bytes:  # noqa: C901
    """Render a full-page dark-theme report image.

    Spec keys:
        title       : str  — bold report title
        subtitle    : str  — smaller subtitle line
        date_range  : str  — shown top-right (e.g. "May 26, 2026 | Full Day 00:00–23:59 IST")
        logo        : str  — branding text shown top-right corner (default "SARVAM AI")
        kpis        : list[{label, value, sub, color}] — coloured KPI boxes at top
        sections    : list[{title, type, headers, rows, caption}] — table / text sections
        observations: list[{level, title, items}] — coloured alert/observation boxes
        footer      : str  — footer text (left side)
    """
    import matplotlib.patches as mpatches

    title        = spec.get("title", "Report")
    subtitle     = spec.get("subtitle", "")
    date_range   = spec.get("date_range", "")
    logo         = spec.get("logo", "SARVAM AI")
    kpis         = spec.get("kpis") or []
    sections     = spec.get("sections") or []
    observations = spec.get("observations") or []
    footer_text  = spec.get("footer", "Generated by Vasooli Bhai · Sarvam Collections Analytics")

    # ── Dynamic height estimation ─────────────────────────────────────
    FIG_W = 13.0
    h  = 1.5                                   # header
    h += 1.8 if kpis else 0                   # KPI row
    for s in sections:
        rows_count = len(s.get("rows") or [])
        h += 0.55 + max(1.5, rows_count * 0.30 + 0.6)
    h += sum(
        0.55 + 0.35 + len(o.get("items") or []) * 0.28
        for o in observations
    )
    h += 0.55                                  # footer
    h = max(h, 5.0)

    fig = plt.figure(figsize=(FIG_W, h))
    fig.patch.set_facecolor(_BG)

    # Current y cursor (figure fraction, top → down)
    y_top  = 1.0
    margin = 0.03          # left/right fraction margin
    inner  = 1.0 - 2 * margin

    def frac(px_h: float) -> float:
        """Convert an absolute height (inches) to figure fraction."""
        return px_h / h

    def add_rect(
        left: float, bottom: float, width: float, height: float,
        facecolor: str, edgecolor: str = "none", lw: float = 0.8,
        radius: float = 0.005,
    ):
        ax = fig.add_axes([left, bottom, width, height])
        ax.set_facecolor(facecolor)
        ax.axis("off")
        bbox = mpatches.FancyBboxPatch(
            (0, 0), 1, 1,
            boxstyle=f"round,pad=0,rounding_size={radius}",
            linewidth=lw, edgecolor=edgecolor, facecolor="none",
            transform=ax.transAxes, clip_on=False,
        )
        ax.add_patch(bbox)
        return ax

    # ── HEADER ────────────────────────────────────────────────────────
    hdr_h = frac(1.3)
    y_top -= hdr_h
    ax_hdr = add_rect(0, y_top, 1.0, hdr_h, _PANEL, _GRID, lw=0.5)

    ax_hdr.text(margin, 0.82, title,
                transform=ax_hdr.transAxes,
                fontsize=16, fontweight="bold", color=_TEXT, va="top")
    if subtitle:
        ax_hdr.text(margin, 0.50, subtitle,
                    transform=ax_hdr.transAxes,
                    fontsize=9, color=_R_TEXT_MID, va="top")
    if date_range:
        ax_hdr.text(1 - margin, 0.82, date_range,
                    transform=ax_hdr.transAxes,
                    fontsize=8.5, color=_R_TEXT_MID, ha="right", va="top")
    if logo:
        ax_hdr.text(1 - margin, 0.35, logo,
                    transform=ax_hdr.transAxes,
                    fontsize=9, fontweight="bold", color=_SARVAM_BLUE,
                    ha="right", va="top")

    y_top -= frac(0.04)

    # ── KPI BOXES ─────────────────────────────────────────────────────
    if kpis:
        kpi_h = frac(1.65)
        y_top -= frac(0.12)

        n     = len(kpis)
        box_w = (inner - (n - 1) * 0.008) / n
        x_cur = margin

        for kpi in kpis:
            color_key  = kpi.get("color", "blue")
            bg, accent = _KPI_COLORS.get(color_key, _KPI_COLORS["blue"])

            ax_k = add_rect(x_cur, y_top - kpi_h, box_w, kpi_h, bg, _GRID, lw=0.8)

            # Coloured accent bar across the top
            top_bar = mpatches.FancyBboxPatch(
                (0, 0.88), 1, 0.12,
                boxstyle="square,pad=0",
                facecolor=accent, edgecolor="none",
                transform=ax_k.transAxes,
            )
            ax_k.add_patch(top_bar)

            # Label (uppercased, secondary colour)
            ax_k.text(0.5, 0.82, kpi.get("label", "").upper(),
                      transform=ax_k.transAxes,
                      fontsize=8.5, fontweight="bold",
                      color=_R_TEXT_MID, ha="center", va="top")

            # Big value in accent colour — adaptive font size
            val_str = str(kpi.get("value", ""))
            vfont_r = 24 if len(val_str) <= 7 else (19 if len(val_str) <= 11 else 15)
            ax_k.text(0.5, 0.56, val_str,
                      transform=ax_k.transAxes,
                      fontsize=vfont_r, fontweight="bold",
                      color=accent, ha="center", va="top")

            # Sub-line (caption / delta)
            sub = str(kpi.get("sub", ""))
            if sub:
                ax_k.text(0.5, 0.20, sub,
                          transform=ax_k.transAxes,
                          fontsize=8, color=_R_TEXT_LITE,
                          ha="center", va="top", wrap=True)

            x_cur += box_w + 0.008

        y_top -= kpi_h + frac(0.14)

    # ── SECTIONS (tables / text) ──────────────────────────────────────
    for sec in sections:
        sec_title = sec.get("title", "")
        sec_type  = sec.get("type", "table")
        headers   = sec.get("headers") or []
        rows_data = sec.get("rows") or []
        caption   = sec.get("caption", "")

        # Section title bar
        title_h = frac(0.48)
        y_top  -= frac(0.10)
        ax_st   = add_rect(margin, y_top - title_h, inner, title_h, _PANEL, _GRID, lw=0.5)
        ax_st.text(0.015, 0.52, f"▪ {sec_title}",
                   transform=ax_st.transAxes,
                   fontsize=10.5, fontweight="bold", color=_TEXT, va="center")
        y_top -= title_h

        # Table body
        if sec_type == "table" and headers and rows_data:
            n_rows = len(rows_data)
            tbl_h  = frac(n_rows * 0.34 + 0.65)
            y_top -= frac(0.04)
            ax_tbl = add_rect(margin, y_top - tbl_h, inner, tbl_h, _PANEL, _GRID, lw=0.5)
            ax_tbl.axis("off")

            def _fmt_cell(v: Any) -> str:
                if v is None or str(v).strip() == "":
                    return "—"
                return textwrap.shorten(str(v), 30, placeholder="…")

            cell_text = [[_fmt_cell(v) for v in row] for row in rows_data]

            tbl = ax_tbl.table(
                cellText=cell_text,
                colLabels=headers,
                cellLoc="center",
                loc="center",
                bbox=[0, 0, 1, 1],
            )
            tbl.auto_set_font_size(False)
            tbl.set_fontsize(9.5)
            tbl.scale(1, 1.7)

            # Header row — Sarvam Blue header on dark table
            for j in range(len(headers)):
                cell = tbl[0, j]
                cell.set_facecolor(_SARVAM_BLUE)
                cell.set_text_props(fontweight="bold", color="#FFFFFF", fontsize=9.5)
                cell.set_edgecolor(_GRID)

            # Data rows — alternating dark panels
            for i in range(1, n_rows + 1):
                row_bg = _PANEL if i % 2 == 0 else "#1A1D23"
                for j in range(len(headers)):
                    cell = tbl[i, j]
                    cell.set_facecolor(row_bg)
                    v = cell_text[i - 1][j]
                    cell.set_text_props(color="#4A5568" if v == "—" else _TEXT, fontsize=9.5)
                    cell.set_edgecolor(_GRID)

            y_top -= tbl_h

        if caption:
            cap_h  = frac(0.30)
            y_top -= frac(0.04)
            ax_cap = fig.add_axes([margin, y_top - cap_h, inner, cap_h])
            ax_cap.axis("off")
            ax_cap.text(0.01, 0.5, f"ℹ️  {caption}",
                        transform=ax_cap.transAxes,
                        fontsize=8, color=_R_TEXT_MID, va="center")
            y_top -= cap_h

        y_top -= frac(0.08)

    # ── OBSERVATIONS / ALERTS ─────────────────────────────────────────
    if observations:
        obs_title_h = frac(0.38)
        y_top      -= frac(0.08)
        ax_ot       = add_rect(margin, y_top - obs_title_h, inner, obs_title_h,
                               _PANEL, _GRID, lw=0.5)
        ax_ot.text(0.015, 0.52, "△ Key Observations",
                   transform=ax_ot.transAxes,
                   fontsize=10.5, fontweight="bold", color=_TEXT, va="center")
        y_top -= obs_title_h

        for obs in observations:
            level     = obs.get("level", "info")
            obs_title = obs.get("title", "")
            items     = obs.get("items") or []
            bg, border_c, text_c = _ALERT_COLORS.get(level, _ALERT_COLORS["info"])

            obs_h  = frac(0.38 + len(items) * 0.28)
            y_top -= frac(0.06)

            ax_obs = add_rect(margin, y_top - obs_h, inner, obs_h,
                              bg, border_c, lw=1.2, radius=0.003)

            icon = {"error": "□", "warning": "△", "info": "○", "success": "●"}.get(level, "▪")
            ax_obs.text(0.012, 0.88,
                        f"{icon}  {obs_title}",
                        transform=ax_obs.transAxes,
                        fontsize=9, fontweight="bold", color=text_c, va="top")

            for k, item in enumerate(items):
                ypos = 0.88 - (k + 1) * (0.28 / obs_h * frac(0.28))
                ax_obs.text(0.025, max(0.05, ypos),
                            f"• {item}",
                            transform=ax_obs.transAxes,
                            fontsize=8.5, color=text_c, va="top", wrap=True)

            y_top -= obs_h

        y_top -= frac(0.08)

    # ── FOOTER ────────────────────────────────────────────────────────
    foot_h  = frac(0.38)
    y_top  -= frac(0.08)
    ax_ft   = add_rect(0, y_top - foot_h, 1.0, foot_h, _PANEL, _GRID, lw=0.5)
    ax_ft.text(margin, 0.5, footer_text,
               transform=ax_ft.transAxes,
               fontsize=7.5, color=_R_TEXT_LITE, va="center")
    ax_ft.text(1 - margin, 0.5, "Data source: Metabase · ClickHouse DB 13",
               transform=ax_ft.transAxes,
               fontsize=7.5, color=_R_TEXT_LITE, ha="right", va="center")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight",
                facecolor=_BG, edgecolor="none")
    plt.close(fig)
    return buf.getvalue()


# ── helpers ───────────────────────────────────────────────────────────────────

def _rotate_xticks(ax: plt.Axes, xs: list[str]) -> None:
    if len(xs) > 10:
        ax.set_xticks(range(len(xs)))
        ax.set_xticklabels(xs, rotation=40, ha="right", fontsize=7)
    elif len(xs) > 6:
        ax.set_xticks(range(len(xs)))
        ax.set_xticklabels(xs, rotation=25, ha="right", fontsize=8)
