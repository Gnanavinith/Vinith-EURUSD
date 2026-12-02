import { useMemo, useState } from 'react'
import {
  ResponsiveContainer, AreaChart, Area, BarChart, Bar, Cell,
  XAxis, YAxis, CartesianGrid, Tooltip, ReferenceLine,
} from 'recharts'
import ChartCard from './ChartCard.jsx'
import FilterBar from './FilterBar.jsx'
import Select from './Select.jsx'
import { downloadCSV, fmtPct, money } from '../utils/formatters.js'

const GREEN = '#13785E'
const RED = '#B93D2B'
const INK = '#0E141E'
const GRID = '#D6DCE6'
const AXIS = { fontSize: 10, fontFamily: 'IBM Plex Mono, monospace', fill: '#5C6B82' }
const TIP = { fontFamily: 'IBM Plex Mono, monospace', fontSize: 11, border: '1px solid #D6DCE6', borderRadius: 0 }

export default function BacktestPanel({ backtest, loading, onRun }) {
  const [tf, setTf] = useState('15m')
  const [entryType, setEntryType] = useState('market')
  const [maxCostR, setMaxCostR] = useState('')
  const [limitBars, setLimitBars] = useState('500')
  const [bdTab, setBdTab] = useState('setup_type')

  const [btSide, setBtSide] = useState('all')
  const [btResult, setBtResult] = useState('all')
  const [btReason, setBtReason] = useState('all')
  const [btSort, setBtSort] = useState('order')

  const btTrades = useMemo(() => backtest?.trades ?? [], [backtest])

  const btCurve = useMemo(() => {
    if (!backtest) return []
    const start = Number(backtest.initial_equity ?? 10000)
    let eq = start
    let peak = start
    const out = [{ n: 0, equity: +start.toFixed(2), dd: 0 }]
    btTrades.forEach((t, i) => {
      eq += Number(t.net_pnl || 0)
      peak = Math.max(peak, eq)
      out.push({ n: i + 1, equity: +eq.toFixed(2), dd: +(((eq - peak) / peak) * 100).toFixed(2) })
    })
    return out
  }, [backtest, btTrades])

  const btPnlBars = useMemo(
    () => btTrades.map((t, i) => ({ n: i + 1, pnl: Number(t.net_pnl || 0) })),
    [btTrades]
  )

  const btReasons = useMemo(() => [...new Set(btTrades.map((t) => t.exit_reason).filter(Boolean))], [btTrades])

  const btRows = useMemo(() => {
    let rows = btTrades.map((t, i) => ({ ...t, _i: i + 1 }))
    if (btSide !== 'all') rows = rows.filter((t) => t.side === btSide)
    if (btResult === 'win') rows = rows.filter((t) => Number(t.net_pnl) > 0)
    if (btResult === 'loss') rows = rows.filter((t) => Number(t.net_pnl) <= 0)
    if (btReason !== 'all') rows = rows.filter((t) => t.exit_reason === btReason)
    if (btSort === 'best') rows.sort((a, b) => b.net_pnl - a.net_pnl)
    if (btSort === 'worst') rows.sort((a, b) => a.net_pnl - b.net_pnl)
    if (btSort === 'latest') rows.sort((a, b) => b._i - a._i)
    return rows
  }, [btTrades, btSide, btResult, btReason, btSort])

  const clearBtFilters = () => {
    setBtSide('all')
    setBtResult('all')
    setBtReason('all')
    setBtSort('order')
  }

  const breakdowns = backtest?.breakdowns || {}
  const activeBd = Object.entries(breakdowns[bdTab] || {})
  const costDiag = backtest?.cost_diagnostics || null
  const flatReasons = Object.entries(backtest?.flat_reasons_count || {}).slice(0, 6)
  const ci95 = backtest?.expectancy_ci_95 || [0, 0]

  return (
    <div className="bg-white border border-[var(--line)] p-4 sm:p-5 space-y-5">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-[var(--line)] pb-4">
        <div>
          <h2 className="font-display text-lg font-medium">Zero-Lookahead Walk-Forward Backtester</h2>
          <p className="font-mono text-[11px] text-[var(--muted)] mt-0.5">
            Evaluates exact live SMC rules + Delta fees/slippage on historical BTCUSD candles (no lookahead).
          </p>
        </div>

        <div className="flex flex-wrap items-end gap-2 font-mono text-xs">
          <Select
            label="Timeframe"
            value={tf}
            onChange={setTf}
            options={[{ value: '15m', label: '15m (1H/4H Bias)' }, { value: '1h', label: '1H (4H Bias)' }]}
          />
          <Select
            label="Entry"
            value={entryType}
            onChange={setEntryType}
            options={[{ value: 'market', label: 'Market' }, { value: 'limit', label: 'Limit Mid' }]}
          />
          <Select
            label="Max Cost R"
            value={maxCostR}
            onChange={setMaxCostR}
            options={[
              { value: '', label: 'Off (Baseline)' },
              { value: '0.15', label: '0.15R Cap' },
              { value: '0.25', label: '0.25R Cap' },
            ]}
          />
          <Select
            label="Bars"
            value={limitBars}
            onChange={setLimitBars}
            options={[
              { value: '500', label: '500 bars' },
              { value: '1000', label: '1,000 bars' },
              { value: '1500', label: '1,500 bars' },
            ]}
          />
          <button
            type="button"
            onClick={() =>
              onRun({
                timeframe: tf,
                entry_order_type: entryType,
                max_cost_r: maxCostR === '' ? undefined : Number(maxCostR),
                limit: Number(limitBars),
              })
            }
            disabled={loading}
            className="bg-[var(--ink)] text-white font-mono text-[11px] uppercase tracking-wider px-4 py-2 hover:bg-black disabled:opacity-50 active:translate-y-[1px] transition-all cursor-pointer"
          >
            {loading ? 'Running...' : 'Run Backtest'}
          </button>
        </div>
      </div>

      {!backtest ? (
        <div className="py-10 text-center font-mono text-xs text-[var(--muted)] border border-dashed border-[var(--line)] bg-[var(--paper)]/50">
          Select parameters above and click &quot;Run Backtest&quot; to inspect net expectancy, cost drag, and setup breakdowns.
        </div>
      ) : backtest.error ? (
        <div className="p-3 border border-[var(--short)]/40 bg-[var(--short-bg)] text-[var(--short)] font-mono text-xs">
          Backtest Error: {backtest.error}
        </div>
      ) : (
        <div className="space-y-5 font-mono text-xs">
          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
            <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Net R (Gross)</div>
              <div className={`text-base font-semibold mt-1 ${Number(backtest.net_r) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                {Number(backtest.net_r) >= 0 ? '+' : ''}{Number(backtest.net_r ?? 0).toFixed(2)}R
              </div>
              <div className="text-[10px] text-[var(--muted)]">Gross {Number(backtest.gross_net_r ?? 0).toFixed(2)}R</div>
            </div>

            <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Expectancy (95% CI)</div>
              <div className={`text-base font-semibold mt-1 ${Number(backtest.expectancy) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                {Number(backtest.expectancy) >= 0 ? '+' : ''}{Number(backtest.expectancy ?? 0).toFixed(3)}R
              </div>
              <div className="text-[10px] text-[var(--muted)]">[{Number(ci95[0]).toFixed(2)}, {Number(ci95[1]).toFixed(2)}]</div>
            </div>

            <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Trades &amp; Fill Rate</div>
              <div className="text-base font-semibold mt-1">{backtest.total_trades} / {backtest.total_signals}</div>
              <div className="text-[10px] text-[var(--muted)]">
                Fill {fmtPct(backtest.fill_rate_pct)} · AdvSel {fmtPct(backtest.adverse_selection_pct)}
              </div>
            </div>

            <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Win Rate &amp; PF</div>
              <div className="text-base font-semibold mt-1">{fmtPct(backtest.win_rate_pct)}</div>
              <div className="text-[10px] text-[var(--muted)]">PF: {backtest.profit_factor} ({backtest.wins}W/{backtest.losses}L)</div>
            </div>

            <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Max Drawdown</div>
              <div className="text-base font-semibold mt-1 text-[var(--short)]">{Number(backtest.max_drawdown_r ?? 0).toFixed(2)}R</div>
              <div className="text-[10px] text-[var(--muted)]">{fmtPct(backtest.max_drawdown_pct)} equity</div>
            </div>

            <div className="bg-[var(--paper)] p-3 border border-[var(--line)]">
              <div className="text-[10px] uppercase text-[var(--muted)]">Net PnL ($10k Ref)</div>
              <div className={`text-base font-semibold mt-1 ${Number(backtest.net_pnl) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                {money(backtest.net_pnl)}
              </div>
              <div className="text-[10px] text-[var(--muted)]">{backtest.return_pct}% return</div>
            </div>
          </div>

          {btTrades.length > 0 && (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              <ChartCard title="Equity Curve" subtitle="Simulated $10k account after fees/slippage">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={btCurve} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                    <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                    <XAxis dataKey="n" tick={AXIS} />
                    <YAxis domain={['auto', 'auto']} tick={AXIS} width={60} />
                    <Tooltip contentStyle={TIP} formatter={(v) => [money(v), 'Equity']} labelFormatter={(l) => `After trade ${l}`} />
                    <Area type="monotone" dataKey="equity" stroke={INK} fill={INK} fillOpacity={0.08} strokeWidth={1.5} isAnimationActive={false} />
                  </AreaChart>
                </ResponsiveContainer>
              </ChartCard>

              <ChartCard title="Drawdown Curve" subtitle="Percent below equity peak">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={btCurve} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                    <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                    <XAxis dataKey="n" tick={AXIS} />
                    <YAxis tick={AXIS} width={45} tickFormatter={(v) => `${v}%`} />
                    <Tooltip contentStyle={TIP} formatter={(v) => [`${v}%`, 'Drawdown']} labelFormatter={(l) => `After trade ${l}`} />
                    <Area type="monotone" dataKey="dd" stroke={RED} fill={RED} fillOpacity={0.14} strokeWidth={1.5} isAnimationActive={false} />
                  </AreaChart>
                </ResponsiveContainer>
              </ChartCard>

              <ChartCard title="PnL per Trade" subtitle="Net realized return per closed trade">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={btPnlBars} margin={{ top: 5, right: 10, left: 0, bottom: 0 }}>
                    <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
                    <XAxis dataKey="n" tick={AXIS} />
                    <YAxis tick={AXIS} width={50} />
                    <Tooltip contentStyle={TIP} formatter={(v) => [money(v), 'PnL']} labelFormatter={(l) => `Trade ${l}`} />
                    <ReferenceLine y={0} stroke={INK} />
                    <Bar dataKey="pnl" isAnimationActive={false}>
                      {btPnlBars.map((d, i) => <Cell key={i} fill={d.pnl >= 0 ? GREEN : RED} />)}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </ChartCard>
            </div>
          )}

          {/* Cost Diagnostics & Flat Scan Reasons */}
          {(costDiag || flatReasons.length > 0) && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {costDiag && (
                <div className="border border-[var(--line)] bg-[var(--paper)]/60 p-3.5 space-y-2">
                  <div className="text-[10px] uppercase tracking-wider text-[var(--muted)] font-semibold">
                    Stop Width &amp; Round-Trip Cost Drag ({costDiag.n_signals} signals)
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-[11px]">
                    <div>Stop Width Median: <b>{costDiag.stop_pct?.median}%</b> ({costDiag.stop_atr?.median} ATR)</div>
                    <div>Market Cost Mean: <b>{costDiag.market_rt_cost_r?.mean}R</b></div>
                    <div>Limit+SL Cost Mean: <b>{costDiag.limit_sl_rt_cost_r?.mean}R</b></div>
                    <div>Cost &gt; 0.25R Share: <b>{costDiag.market_rt_cost_r?.gt_0_25R_pct}%</b> (Mkt)</div>
                  </div>
                </div>
              )}
              {flatReasons.length > 0 && (
                <div className="border border-[var(--line)] bg-[var(--paper)]/60 p-3.5 space-y-2">
                  <div className="text-[10px] uppercase tracking-wider text-[var(--muted)] font-semibold">
                    Top Scanner Flat / Filter Reasons
                  </div>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-[11px]">
                    {flatReasons.map(([k, v]) => (
                      <div key={k} className="flex justify-between gap-2 truncate">
                        <span className="truncate text-[var(--muted)]">{k}</span>
                        <b>{v}</b>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Setup / Session / Regime Breakdowns */}
          {activeBd.length > 0 && (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-1.5">
                {[
                  ['setup_type', 'By Setup'],
                  ['session', 'By Session'],
                  ['regime', 'By Regime'],
                  ['htf_bias', 'By HTF Bias'],
                  ['hour_of_day', 'By Hour UTC'],
                ].map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setBdTab(key)}
                    className={`px-2.5 py-1 text-[10px] uppercase tracking-wider border cursor-pointer ${
                      bdTab === key
                        ? 'bg-[var(--ink)] text-white border-[var(--ink)]'
                        : 'bg-[var(--paper)] text-[var(--muted)] border-[var(--line)] hover:text-[var(--ink)]'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div className="overflow-x-auto border border-[var(--line)]">
                <table className="w-full text-left min-w-[540px]">
                  <thead className="bg-[var(--paper)] border-b border-[var(--line)] text-[10px] uppercase tracking-widest text-[var(--muted)]">
                    <tr>
                      <th className="p-2">Bucket</th>
                      <th className="p-2 text-right">Sigs</th>
                      <th className="p-2 text-right">Resolved</th>
                      <th className="p-2 text-right">Wins</th>
                      <th className="p-2 text-right">WR%</th>
                      <th className="p-2 text-right">Avg R</th>
                      <th className="p-2 text-right">Net R</th>
                      <th className="p-2 text-right">PF</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--line)]">
                    {activeBd.map(([k, st]) => (
                      <tr key={k} className="hover:bg-[var(--paper)]/70">
                        <td className="p-2 font-medium">{k}</td>
                        <td className="p-2 text-right text-[var(--muted)]">{st.signals}</td>
                        <td className="p-2 text-right">{st.resolved}</td>
                        <td className="p-2 text-right">{st.wins}</td>
                        <td className="p-2 text-right">{st.win_rate_pct}%</td>
                        <td className={`p-2 text-right ${st.avg_r >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>{st.avg_r}R</td>
                        <td className={`p-2 text-right font-semibold ${st.net_r >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>{st.net_r}R</td>
                        <td className="p-2 text-right">{st.profit_factor}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Filtered Trade Log */}
          {btTrades.length > 0 && (
            <div className="space-y-3">
              <FilterBar
                shown={btRows.length}
                total={btTrades.length}
                onClear={clearBtFilters}
                onExport={() => downloadCSV('backtest-trades.csv', btRows.map(({ _i, ...r }) => ({ trade: _i, ...r })))}
              >
                <Select label="Side" value={btSide} onChange={setBtSide} options={[
                  { value: 'all', label: 'All' }, { value: 'long', label: 'Long' }, { value: 'short', label: 'Short' },
                ]} />
                <Select label="Result" value={btResult} onChange={setBtResult} options={[
                  { value: 'all', label: 'All' }, { value: 'win', label: 'Wins' }, { value: 'loss', label: 'Losses' },
                ]} />
                <Select label="Exit reason" value={btReason} onChange={setBtReason} options={[
                  { value: 'all', label: 'All' }, ...btReasons.map((r) => ({ value: r, label: r })),
                ]} />
                <Select label="Sort" value={btSort} onChange={setBtSort} options={[
                  { value: 'order', label: 'Oldest first' }, { value: 'latest', label: 'Latest first' },
                  { value: 'best', label: 'Best PnL' }, { value: 'worst', label: 'Worst PnL' },
                ]} />
              </FilterBar>

              <div className="overflow-x-auto max-h-[320px] overflow-y-auto border border-[var(--line)]">
                <table className="w-full text-left min-w-[660px]">
                  <thead className="bg-[var(--paper)] border-b border-[var(--line)] text-[var(--muted)] text-[10px] uppercase tracking-widest sticky top-0">
                    <tr>
                      <th className="p-2.5">#</th>
                      <th className="p-2.5">Side</th>
                      <th className="p-2.5">Setup</th>
                      <th className="p-2.5">Session</th>
                      <th className="p-2.5">Entry</th>
                      <th className="p-2.5">Exit</th>
                      <th className="p-2.5">Reason</th>
                      <th className="p-2.5">Net R</th>
                      <th className="p-2.5">Net PnL</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--line)]">
                    {btRows.length === 0 && <tr><td colSpan={9} className="p-4 text-center text-[var(--muted)]">No trades match these filters.</td></tr>}
                    {btRows.map((t) => (
                      <tr key={t._i} className="hover:bg-[var(--paper)]">
                        <td className="p-2.5 text-[var(--muted)]">{t._i}</td>
                        <td className="p-2.5">
                          <span className={`px-2 py-0.5 text-[10px] uppercase font-medium border ${t.side === 'long' ? 'bg-[var(--long-bg)] text-[var(--long)] border-[var(--long)]/30' : 'bg-[var(--short-bg)] text-[var(--short)] border-[var(--short)]/30'}`}>
                            {t.side}
                          </span>
                        </td>
                        <td className="p-2.5">{t.setup_type || '-'}</td>
                        <td className="p-2.5 text-[var(--muted)]">{t.session || '-'}</td>
                        <td className="p-2.5">{money(t.entry_price)}</td>
                        <td className="p-2.5">{money(t.exit_price)}</td>
                        <td className="p-2.5">{t.exit_reason}</td>
                        <td className={`p-2.5 font-medium ${Number(t.realized_r) >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                          {Number(t.realized_r) >= 0 ? '+' : ''}{Number(t.realized_r ?? 0).toFixed(2)}R
                        </td>
                        <td className={`p-2.5 font-medium ${t.net_pnl >= 0 ? 'text-[var(--long)]' : 'text-[var(--short)]'}`}>
                          {money(t.net_pnl)} ({Number(t.return_pct).toFixed(2)}%)
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
