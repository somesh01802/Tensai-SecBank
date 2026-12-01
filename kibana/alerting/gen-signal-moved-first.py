import json, sys

# (key, label, index, filter, metric agg, value expression in Vega)
SIGS = [
    ("gw", "payment_gw latency", "traces-apm*",
     {"bool": {"filter": [{"term": {"processor.event": "span"}}, {"term": {"span.destination.service.resource": "payment_gw"}}]}},
     {"m": {"avg": {"field": "span.duration.us"}}}, "datum.m.value"),
    ("bill", "Bill pay completion", "bank-journey-health",
     {"term": {"journey.name": "bill_pay"}},
     {"c": {"sum": {"field": "health.completed"}}, "a": {"sum": {"field": "health.attempts"}}}, "datum.a.value ? datum.c.value / datum.a.value : null"),
    ("psvc", "payments-svc latency", "traces-apm*",
     {"bool": {"filter": [{"term": {"processor.event": "transaction"}}, {"term": {"service.name": "payments-svc"}}]}},
     {"m": {"avg": {"field": "transaction.duration.us"}}}, "datum.m.value"),
    ("pool", "Gateway connection pool", "metrics-bank.platform-*",
     {"exists": {"field": "jvm.http_pool.used"}},
     {"m": {"max": {"field": "jvm.http_pool.used"}}}, "datum.m.value"),
    ("retry", "Retry queue depth", "metrics-bank.platform-*",
     {"term": {"queue.name": "payment-retries"}},
     {"m": {"max": {"field": "queue.depth"}}}, "datum.m.value"),
    ("autopay", "Autopay runs per minute", "logs-bank.business-*",
     {"term": {"event.category": "autopay_run"}},
     {}, "datum.doc_count"),
    ("apigw", "api-gateway latency", "traces-apm*",
     {"bool": {"filter": [{"term": {"processor.event": "transaction"}}, {"term": {"service.name": "api-gateway"}}]}},
     {"m": {"avg": {"field": "transaction.duration.us"}}}, "datum.m.value"),
    ("pg", "Postgres lock waits", "metrics-bank.platform-*",
     {"exists": {"field": "postgresql.lock_waits"}},
     {"m": {"max": {"field": "postgresql.lock_waits"}}}, "datum.m.value"),
    ("web", "web-ui page load", "logs-bank.business-*",
     {"term": {"event.action": "page-load"}},
     {"m": {"avg": {"field": "event.duration"}}}, "datum.m.value"),
]

data = []
for key, label, index, flt, metric, val in SIGS:
    h = {"date_histogram": {"field": "@timestamp", "fixed_interval": "1m", "min_doc_count": 0}}
    if metric:
        h["aggs"] = metric
    data.append({
        "name": key,
        "url": {"%context%": True, "%timefield%": "@timestamp", "index": index,
                "body": {"size": 0, "aggs": {"f": {"filter": flt, "aggs": {"h": h}}}}},
        "format": {"property": "aggregations.f.h.buckets"},
        "transform": [
            {"type": "formula", "as": "sig", "expr": f"'{key}'"},
            {"type": "formula", "as": "t", "expr": "datum.key"},
            {"type": "formula", "as": "v", "expr": val},
            {"type": "filter", "expr": "isValid(datum.v)"},
        ],
    })

data += [
    {"name": "all", "source": [s[0] for s in SIGS], "transform": [
        {"type": "window", "groupby": ["sig"], "sort": {"field": "t"}, "ops": ["row_number"], "as": ["i"]},
        {"type": "joinaggregate", "groupby": ["sig"], "ops": ["count"], "as": ["n"]},
        # Baseline = first 40% of the selected time range for that signal.
        {"type": "formula", "as": "vb", "expr": "datum.i <= datum.n * 0.4 ? datum.v : null"},
        {"type": "joinaggregate", "groupby": ["sig"], "fields": ["vb", "vb"], "ops": ["mean", "stdev"], "as": ["base", "sd"]},
        # Moved = beyond 3 standard deviations AND at least 15% away from the baseline, after the baseline window.
        {"type": "formula", "as": "tm", "expr": "datum.i > datum.n * 0.4 && abs(datum.v - datum.base) > max(3 * (datum.sd || 0), 0.15 * abs(datum.base), 1e-9) ? datum.t : null"},
    ]},
    {"name": "range", "source": "all", "transform": [
        {"type": "aggregate", "fields": ["t", "t"], "ops": ["min", "max"], "as": ["t0", "t1"]}]},
    {"name": "moved", "source": "all", "transform": [
        {"type": "aggregate", "groupby": ["sig"], "fields": ["tm"], "ops": ["min"], "as": ["first"]}]},
    {"name": "rows", "values": [{"sig": s[0], "label": s[1]} for s in SIGS], "transform": [
        {"type": "lookup", "from": "moved", "key": "sig", "fields": ["sig"], "values": ["first"]},
        {"type": "formula", "as": "k", "expr": "isValid(datum.first) ? datum.first : 9e15"},
        {"type": "window", "sort": {"field": "k"}, "ops": ["row_number"], "as": ["r"]},
        {"type": "formula", "as": "y", "expr": "62 + (datum.r - 1) * 32"},
        {"type": "formula", "as": "hasM", "expr": "isValid(datum.first) ? 1 : 0"},
    ]},
    {"name": "cnt", "source": "rows", "transform": [{"type": "aggregate", "fields": ["hasM"], "ops": ["sum"], "as": ["m"]}]},
]

spec = {
    "$schema": "https://vega.github.io/schema/vega/v5.json",
    "description": "SecBank 'Which signal moved first': for each signal, the first minute it left its baseline in the selected time range (baseline = first 40% of the range; moved = more than 3 standard deviations and 15% away). Dashboard > Add panel > Custom visualization (Vega) > paste this file > Update > Save.",
    "autosize": {"type": "fit", "contains": "padding"},
    "padding": 8,
    "background": "transparent",
    "config": {"view": {"stroke": None}, "text": {"font": "Inter, sans-serif"}},
    "signals": [
        {"name": "left", "value": 190},
        {"name": "fx", "update": "data('rows').length && isValid(data('rows')[0].first) ? data('rows')[0] : null"},
        {"name": "nMoved", "update": "data('cnt').length ? data('cnt')[0].m : 0"},
    ],
    "data": data,
    "scales": [{"name": "x", "type": "time", "range": [{"signal": "left + 10"}, {"signal": "width - 80"}],
                "domain": {"data": "all", "field": "t"}, "nice": False}],
    "axes": [{"orient": "bottom", "scale": "x",
              "tickCount": 4, "format": "%H:%M", "labelColor": "#98a2b3", "domain": False, "ticks": False, "grid": False, "labelFontSize": 11}],
    "marks": [
        {"type": "text", "encode": {"update": {"x": {"value": 0}, "y": {"value": 14}, "text": {"value": "Which signal moved first"},
            "fontSize": {"value": 15}, "fontWeight": {"value": "bold"}, "fill": {"value": "#dfe5ef"}}}},
        {"type": "text", "encode": {"update": {"x": {"signal": "width"}, "y": {"value": 14}, "align": {"value": "right"},
            "text": {"value": "first change per signal, selected time range"}, "fontSize": {"value": 12}, "fill": {"value": "#98a2b3"}}}},
        {"type": "rule", "from": {"data": "rows"}, "encode": {"update": {"x": {"signal": "left + 10"}, "x2": {"signal": "width - 80"},
            "y": {"field": "y"}, "stroke": {"value": "rgba(255,255,255,0.07)"}}}},
        {"type": "text", "from": {"data": "rows"}, "encode": {"update": {"x": {"signal": "left"}, "y": {"field": "y", "offset": 4}, "align": {"value": "right"},
            "text": {"field": "label"}, "fontSize": {"value": 13}, "fill": {"value": "#c5ccd8"}}}},
        {"type": "symbol", "from": {"data": "rows"}, "encode": {"update": {
            "x": {"signal": "isValid(datum.first) ? scale('x', datum.first) : 0"}, "y": {"field": "y"}, "size": {"value": 180},
            "fill": {"signal": "datum.r == 1 ? '#d6342c' : datum.r <= 3 ? '#f08080' : '#e6a700'"},
            "opacity": {"signal": "isValid(datum.first) ? 1 : 0"}}}},
        {"type": "text", "from": {"data": "rows"}, "encode": {"update": {
            "x": {"signal": "isValid(datum.first) ? scale('x', datum.first) + 12 : left + 14"}, "y": {"field": "y", "offset": 4},
            "text": {"signal": "isValid(datum.first) ? timeFormat(datum.first, '%H:%M') : 'no change'"},
            "font": {"signal": "isValid(datum.first) ? 'monospace' : 'Inter, sans-serif'"}, "fontSize": {"value": 12},
            "fill": {"signal": "isValid(datum.first) ? '#dfe5ef' : '#2fd18b'"}}}},
        {"type": "text", "encode": {"update": {"x": {"value": 0}, "y": {"value": 34},
            "text": {"signal": "fx ? fx.label + ' moved first, at ' + timeFormat(fx.first, '%H:%M') + '. ' + (nMoved - 1) + ' other signal(s) followed; ' + (data('rows').length - nMoved) + ' never moved.' : 'No signal moved in the selected time range.'"},
            "fontSize": {"value": 12}, "fill": {"value": "#6a717d"}}}},
    ],
}
json.dump(spec, open(sys.argv[1], "w", encoding="utf-8"), indent=1)
print("ok", len(SIGS), "signals")
