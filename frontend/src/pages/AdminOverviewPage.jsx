import React, { useEffect, useRef, useState } from 'react';
import { requestJson } from '../api/apiClient.js';
import { ManagementEntries } from './RouteAccess.jsx';
import './admin-overview.css';

const metrics = [
  { key: 'pending_pickups', label: '今日待取件', href: '#admin/bookings/today-pickups', link: '查看待取件訂單' },
  { key: 'pending_returns', label: '今日待歸還', href: '#admin/bookings/today-returns', link: '查看待歸還訂單' },
  { key: 'pending_alerts', label: '待處理異常', href: '#admin/risks/unresolved', link: '查看待處理與調查中的警示' },
];

function OrderTrend({ days }) {
  const chartRef = useRef(null);
  const [chartError, setChartError] = useState(false);

  useEffect(() => {
    const node = document.createElement('div');
    chartRef.current.append(node);
    let active = true;
    let plotly;
    setChartError(false);

    import('plotly.js-basic-dist-min').then(async ({ default: Plotly }) => {
      if (!active) return;
      plotly = Plotly;
      const dates = days.map(day => day.date);
      const orders = days.map(day => day.orders);
      const peak = Math.max(1, ...orders);
      await Plotly.newPlot(node, [{
        x: dates,
        y: orders,
        type: 'scatter',
        mode: 'lines+markers',
        line: { color: '#386950', width: 3 },
        marker: { size: 8 },
        hovertemplate: '%{x}<br>%{y} 筆<extra></extra>',
      }], {
        autosize: true,
        height: 260,
        margin: { t: 12, r: 16, b: 36, l: 44 },
        font: { color: '#30483a', size: 12 },
        xaxis: { type: 'category', tickvals: dates, ticktext: dates.map(date => date.slice(5).replace('-', '/')),
          fixedrange: true },
        yaxis: { range: [-0.08 * peak, peak * 1.12],
          tick0: 0, dtick: Math.max(1, Math.ceil(peak / 5)), gridcolor: '#edf2eb', fixedrange: true },
      }, { responsive: true, displayModeBar: false, displaylogo: false });
      if (!active) Plotly.purge(node);
    }).catch(() => {
      if (active) setChartError(true);
    });

    return () => {
      active = false;
      if (plotly) plotly.purge(node);
      node.remove();
    };
  }, [days]);

  return <section className="overview-trend" aria-labelledby="overview-trend-heading">
    <h2 id="overview-trend-heading">訂單趨勢</h2>
    <p>最近 7 天每日新增訂單</p>
    <div className="overview-plot" ref={chartRef} hidden={chartError} aria-hidden="true" />
    {chartError && <p role="status">圖表暫時無法顯示，可查看下方每日筆數。</p>}
    <details open={chartError}>
      <summary>查看每日筆數</summary>
      <ul className="overview-trend-labels" role="list">
        {days.map(day => <li key={day.date}>
          <time dateTime={day.date}>{day.date.slice(5).replace('-', '/')}</time>
          <strong>{day.orders} 筆</strong>
        </li>)}
      </ul>
    </details>
  </section>;
}

export default function AdminOverviewPage({ access }) {
  const [state, setState] = useState({ loading: true });
  const [version, setVersion] = useState(0);
  const canRead = access.adminBookings || access.risks;

  useEffect(() => {
    if (!canRead) return;
    const controller = new AbortController();
    setState({ loading: true });
    requestJson('/api/v1/admin/overview', { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) setState({ data });
    }).catch(() => {
      if (!controller.signal.aborted) setState({ error: true });
    });
    return () => controller.abort();
  }, [canRead, version]);

  const { data, loading, error } = state;
  const visibleMetrics = metrics.filter(({ key }) => key === 'pending_alerts' ? access.risks : access.adminBookings);
  return <section className="dashboard overview-page">
    <div className="overview-heading">
      <div>
        <h1>{access.owner ? '系統擁有者儀表板' : '營運概覽'}</h1>
        {data?.date && <p><time dateTime={data.date}>{data.date}</time> · 台灣時間</p>}
      </div>
      {canRead && <button className="booking-secondary" type="button" disabled={loading}
        onClick={() => setVersion(value => value + 1)}>重新整理</button>}
    </div>
    {!canRead && (access.units || access.permissions || access.support) && <p>目前帳號可使用下方的管理功能。</p>}
    {canRead && loading && <p role="status">正在讀取營運資料…</p>}
    {canRead && error && <p className="booking-error" role="alert">營運資料暫時無法載入，請重新整理。</p>}
    {canRead && data && <div className="overview-metrics">
      {visibleMetrics.map(({ label, key, href, link }) => typeof data[key] === 'number' && (
        <a className="overview-metric" key={key} href={href}>
          <span>{label}</span>
          <strong>{data[key]} <small>筆</small></strong>
          <span className="overview-link">{link} <span aria-hidden="true">→</span></span>
        </a>
      ))}
    </div>}
    <ManagementEntries access={access} />
    {access.adminBookings && data?.order_trend && <OrderTrend days={data.order_trend} />}
  </section>;
}
