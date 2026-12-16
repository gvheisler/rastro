"""Draws a ChartSpec with Altair, in the brand's tokens (docs/brand/graficos.md)."""

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from rastro.agent.charts import ChartSpec, compact
from rastro.app import brand

log = logging.getLogger(__name__)
FONT = "Public Sans, sans-serif"
# Axis numbers in Brazilian Portuguese; Vega has no pt-BR suffixes.
AXIS_NUMBER = (
    "datum.value == 0 ? '0' : abs(datum.value) >= 1e9 ? "
    "replace(format(datum.value / 1e9, '.3~g'), '.', ',') + ' bi' : abs(datum.value) >= 1e6 ? "
    "replace(format(datum.value / 1e6, '.3~g'), '.', ',') + ' mi' : abs(datum.value) >= 1e3 ? "
    "replace(format(datum.value / 1e3, '.3~g'), '.', ',') + ' mil' : "
    "replace(format(datum.value, '.3~g'), '.', ',')"
)


@dataclass(frozen=True)
class Palette:
    series: tuple[str, ...]
    text: str
    secondary: str
    surface: str
    grid: str
    axis: str


LIGHT = Palette(
    ("#008a9e", "#c14f18", "#6b4ec7", "#dfa72a", "#ba469f", "#9da7a8"),
    "#141e24", "#4b565c", "#ffffff", "#dbddd8", "#9da7a8",
)  # fmt: skip
DARK = Palette(
    ("#0091a3", "#cd5630", "#7f62d5", "#c3931b", "#d569b0", "#656f75"),
    "#edede8", "#c3c9c5", "#141e24", "#2c373d", "#656f75",
)  # fmt: skip


def palette() -> Palette:
    return DARK if brand.theme() == "dark" else LIGHT


def render_chart(spec: ChartSpec, key: str, source: str = "") -> None:
    draw_chart(spec, key, source)
    render_notes(spec.notes)


def draw_chart(spec: ChartSpec, key: str, source: str = "", *, narrow: bool = False) -> None:
    """The title is page text, so that it wraps on a phone instead of being cut."""
    try:
        chart = build_chart(spec, palette(), source, narrow=narrow)
    except Exception:
        # A chart is an extra: the answer and its table show without it.
        log.warning("could not draw the chart", exc_info=True)
        return
    st.markdown(f"**{spec.title}**")
    st.altair_chart(chart, theme=None, key=key, width="stretch")


def render_notes(notes: Sequence[str]) -> None:
    if notes:
        st.caption("  \n".join(note.replace("*", "\\*") for note in dict.fromkeys(notes)))


def build_chart(
    spec: ChartSpec, colors: Palette, source: str = "", *, narrow: bool = False
) -> alt.LayerChart:
    frame = pd.DataFrame(
        {
            "x": [p.x for p in spec.points],
            "series": [p.series for p in spec.points],
            "value": [p.value for p in spec.points],
            "exact": [p.exact for p in spec.points],
            "partial": [p.partial for p in spec.points],
            "label": [compact(p.value, spec.unit) for p in spec.points],
            "order": [dict(spec.series)[p.series] for p in spec.points],
            "source": source,
        }
    )
    draw = {"bars": _bars, "line": _lines, "columns": _columns, "stacked": _stacked}[spec.kind]
    chart = draw(spec, frame, colors, narrow)
    return _styled(chart, spec.description, colors)


def _height(plot: int, spec: ChartSpec) -> int:
    """Streamlit fits legend and axis inside the height, so they are added to it."""
    rows = len(spec.series) if len(spec.series) > 3 else int(len(spec.series) > 1)
    axis = 0 if spec.kind == "bars" else 24
    return plot + axis + (rows * 16 + 8 if rows else 0)


def _styled(chart: Any, description: str, colors: Palette) -> alt.LayerChart:
    return (
        chart.properties(
            description=description,
            background="transparent",
        )
        .configure_view(stroke=None)
        .configure_axis(
            labelFont=FONT,
            labelFontSize=12,
            labelColor=colors.secondary,
            titleFont=FONT,
            gridColor=colors.grid,
            gridWidth=1,
            domainColor=colors.axis,
            ticks=False,
            labelPadding=6,
            title=None,
        )
        .configure_legend(
            orient="top",
            direction="horizontal",
            title=None,
            labelFont=FONT,
            labelFontSize=12,
            labelColor=colors.secondary,
            labelLimit=240,
            symbolType="square",
            symbolStrokeWidth=0,
            offset=8,
        )
    )


def _scale(spec: ChartSpec, colors: Palette) -> alt.Scale:
    return alt.Scale(
        domain=[name for name, _ in spec.series],
        range=[colors.series[slot] for _, slot in spec.series],
    )


def _color(spec: ChartSpec, colors: Palette) -> Any:
    names = [name for name, _ in spec.series]
    # One name per row: side by side, a phone cuts the second column off.
    legend = alt.Legend(columns=1 if len(names) > 3 else 0) if len(names) > 1 else None
    return alt.Color("series:N", scale=_scale(spec, colors), sort=names, legend=legend)


def _tooltip(spec: ChartSpec) -> list[alt.Tooltip]:
    names = {"ano": "Ano", "mês": "Mês", "item": "Item"}
    return [
        alt.Tooltip("x:N", title=names.get(spec.x_label, spec.x_label)),
        alt.Tooltip("series:N", title="Valor" if len(spec.series) == 1 else "Série"),
        alt.Tooltip("exact:N", title="Exato"),
        alt.Tooltip("source:N", title="Fonte"),
    ]


def _time_axis(spec: ChartSpec) -> alt.X:
    partial = sorted({p.x for p in spec.points if p.partial})
    mark = f"indexof({json.dumps(partial)}, datum.value) >= 0 ? datum.value + '*' : datum.value"
    return alt.X(
        "x:O",
        sort=list(spec.x_order),
        scale=alt.Scale(domain=list(spec.x_order)),
        axis=alt.Axis(labelAngle=0, grid=False, labelExpr=mark, labelOverlap=True),
    )


def _value_axis(spec: ChartSpec) -> alt.Y:
    prefix = "'R$ ' + " if spec.unit == "brl" else ""
    expression = f"datum.value == 0 ? '0' : {prefix}({AXIS_NUMBER})"
    axis = alt.Axis(labelExpr=expression, tickCount=4, domain=False)
    return alt.Y("value:Q", axis=axis, scale=alt.Scale(zero=True, nice=4))


def _bars(spec: ChartSpec, frame: pd.DataFrame, colors: Palette, narrow: bool) -> alt.LayerChart:
    grouped = len(spec.series) > 1
    size = 14 if grouped else 16
    y = alt.Y(
        "x:N",
        sort=list(spec.x_order),
        axis=alt.Axis(labelLimit=130 if narrow else 190, domain=False, grid=False),
        scale=alt.Scale(paddingInner=0.28 if grouped else 0.35, paddingOuter=0.1),
    )
    # Room at the end of the longest bar for its label, on a phone too.
    top, low = frame["value"].max(), min(frame["value"].min(), 0)
    x = alt.X(
        "value:Q",
        axis=None,
        scale=alt.Scale(domain=[low, max(top, 0) * (1.7 if narrow else 1.4)], nice=False),
    )
    base = alt.Chart(frame).encode(y=y, x=x, tooltip=_tooltip(spec))
    if grouped:
        base = base.encode(yOffset=alt.YOffset("series:N", sort=[n for n, _ in spec.series]))
    bars = base.mark_bar(cornerRadiusEnd=4, height=size).encode(color=_color(spec, colors))
    labels = base.mark_text(align="left", dx=6, font=FONT, fontSize=12, color=colors.text).encode(
        text="label:N"
    )
    return alt.layer(bars, labels).properties(
        height=_height((44 if grouped else 26) * len(spec.x_order), spec)
    )


def _lines(spec: ChartSpec, frame: pd.DataFrame, colors: Palette, narrow: bool) -> alt.LayerChart:
    # The year still running is a dashed segment that starts at the last complete one.
    complete = frame[~frame["partial"]]
    last = complete.groupby("series", as_index=False).tail(1)
    running = pd.concat([last, frame[frame["partial"]]])
    hover = alt.selection_point(
        on="mouseover", nearest=True, encodings=["x"], empty=False, clear="mouseout"
    )
    x, y, color = _time_axis(spec), _value_axis(spec), _color(spec, colors)
    line = alt.Chart(complete).mark_line(strokeWidth=2, strokeJoin="round", strokeCap="round")
    dashed = alt.Chart(running).mark_line(strokeWidth=2, strokeDash=[5, 4])
    dots = alt.Chart(frame).mark_point(
        size=64, filled=True, opacity=1, stroke=colors.surface, strokeWidth=2
    )
    hollow = alt.Chart(frame[frame["partial"]]).mark_point(
        size=64, filled=True, opacity=1, fill=colors.surface, strokeWidth=2
    )
    rule = (
        alt.Chart(frame)
        .mark_rule(color=colors.axis)
        .encode(
            x=x, opacity=alt.condition(hover, alt.value(1), alt.value(0)), tooltip=_tooltip(spec)
        )
    )
    layers = [
        rule.add_params(hover),
        line.encode(x=x, y=y, color=color),
        dashed.encode(x=x, y=y, color=color),
        dots.encode(x=x, y=y, color=color, tooltip=_tooltip(spec)),
        hollow.encode(
            x=x, y=y, tooltip=_tooltip(spec),
            stroke=alt.Stroke("series:N", scale=_scale(spec, colors), legend=None),
        ),
    ]  # fmt: skip
    if len(spec.series) == 1:
        # The highest point and the last one; the axis and the table carry the others.
        peak, end = int(frame["value"].idxmax()), int(frame.index[-1])
        falling = frame["value"].iloc[-1] < frame["value"].iloc[-2]
        for index, below in {peak: False, end: falling and end != peak}.items():
            layers.append(
                alt.Chart(frame.loc[[index]])
                .mark_text(
                    dy=18 if below else -14,
                    font=FONT, fontSize=12, fontWeight=600, color=colors.text,
                )
                .encode(x=x, y=y, text="label:N")
            )  # fmt: skip
    return alt.layer(*layers).properties(height=_height(150 if narrow else 220, spec))


def _columns(spec: ChartSpec, frame: pd.DataFrame, colors: Palette, narrow: bool) -> alt.LayerChart:
    grouped = len(spec.series) > 1
    base = alt.Chart(frame).encode(
        x=_time_axis(spec),
        y=_value_axis(spec),
        tooltip=_tooltip(spec),
        fillOpacity=alt.condition("datum.partial", alt.value(0.35), alt.value(1)),
        color=_color(spec, colors),
    )
    if grouped:
        base = base.encode(
            xOffset=alt.XOffset(
                "series:N", sort=[n for n, _ in spec.series], scale=alt.Scale(paddingInner=0.12)
            )
        )
    bars = base.mark_bar(
        cornerRadiusEnd=4, width=alt.RelativeBandSize(0.9) if grouped else alt.RelativeBandSize(0.6)
    )
    layers = [bars]
    if not grouped and len(spec.x_order) <= 8:
        layers.append(
            alt.Chart(frame)
            .mark_text(dy=-8, font=FONT, fontSize=12, color=colors.text)
            .encode(x=_time_axis(spec), y=_value_axis(spec), text="label:N")
        )
    return alt.layer(*layers).properties(height=_height(190, spec))


def _stacked(spec: ChartSpec, frame: pd.DataFrame, colors: Palette, narrow: bool) -> alt.LayerChart:
    bars = (
        alt.Chart(frame)
        # The stroke in the surface colour is the 2px gap between segments.
        .mark_bar(stroke=colors.surface, width=alt.RelativeBandSize(0.62))
        .encode(
            x=_time_axis(spec),
            y=_value_axis(spec),
            color=_color(spec, colors),
            order=alt.Order("order:Q"),
            # On a sliver the gap would hide the bar itself.
            strokeWidth=alt.condition(
                alt.datum.value > frame["value"].max() / 25, alt.value(1.5), alt.value(0)
            ),
            fillOpacity=alt.condition("datum.partial", alt.value(0.45), alt.value(1)),
            tooltip=_tooltip(spec),
        )
    )
    return alt.layer(bars).properties(height=_height(230, spec))
