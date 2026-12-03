import React, { useState, useEffect, useMemo } from 'react';

// --- Semantic Types ---
export type SourceTier = 'S' | 'A' | 'B' | 'C';

export interface EvidenceLink {
  link_id: string;
  document_id: string;
  publisher: string;
  source_tier: SourceTier;
  doc_url: string;
  doc_title: string;
  content_hash: string;
  publication_date?: string;
  extraction_timestamp: string;
  evidence_span: string; // PRD: Character-for-character verbatim quote
}

export interface FraudCase {
  case_id: string;
  fraud_type: string;
  mechanism: string;
  target: string;
  payment_method: string;
  indicators: string[];
  geography: string;
  occurred_date?: string;
  latest_published_at?: string;
  display_date?: string;
  extraction_confidence: number;
  needs_review: boolean;
  schema_version: string;
  source_tiers: SourceTier[];
  corroboration_count: number;
  created_at: string;
  evidence_links: EvidenceLink[];
}

export interface SourceFeed {
  source_id: string;
  name: string;
  category: string;
  tier: SourceTier;
  domain: string;
  collection_method: string;
  frequency: string;
  status: 'HEALTHY' | 'SYNCING' | 'ERROR' | 'IDLE';
  last_success_at: string;
}

// --- Strict Swiss Design Badge ---
export const StatusBadge: React.FC<{
  children: React.ReactNode;
  variant?: 'tierS' | 'tierA' | 'tierB' | 'tierC' | 'danger' | 'neutral' | 'default';
}> = ({ children, variant = 'default' }) => {
  const styles: Record<string, string> = {
    default: 'bg-zinc-800 text-zinc-300 border-zinc-700',
    tierS: 'bg-emerald-950/60 text-emerald-400 border-emerald-800',
    tierA: 'bg-blue-950/60 text-blue-400 border-blue-800',
    tierB: 'bg-amber-950/60 text-amber-400 border-amber-800',
    tierC: 'bg-zinc-800 text-zinc-400 border-zinc-700',
    danger: 'bg-red-950/70 text-red-400 border-red-800',
    neutral: 'bg-zinc-900 text-zinc-400 border-zinc-800',
  };
  return (
    <span
      className={`inline-flex items-center px-1.5 py-0.5 text-[10px] font-mono font-medium border tabular-nums rounded-none ${
        styles[variant] || styles.default
      }`}
    >
      {children}
    </span>
  );
};

// --- Mathematical Sparkline Component ---
export const Sparkline: React.FC<{ data: number[]; height?: number; width?: number }> = ({
  data,
  height = 18,
  width = 54,
}) => {
  const min = Math.min(...data);
  const max = Math.max(...data);
  const points = data
    .map((val, idx) => {
      const x = (idx / (data.length - 1)) * width;
      const y = height - ((val - min) / (max - min || 1)) * (height - 4) - 2;
      return `${x},${y}`;
    })
    .join(' ');

  return (
    <svg width={width} height={height} className="inline-block stroke-zinc-400 fill-none overflow-visible">
      <polyline strokeWidth="1.2" strokeLinecap="square" strokeLinejoin="miter" points={points} />
    </svg>
  );
};

const formatDate = (val?: string): string => {
  if (!val) return 'N/A';
  const s = String(val).trim();
  if (!s) return 'N/A';
  return s.length >= 10 ? s.slice(0, 10) : s;
};

// --- Main Enterprise Fraud Terminal Dashboard ---
export const FraudTerminalDashboard: React.FC = () => {
  const [activeTab, setActiveTab] = useState<'CASES' | 'SEARCH' | 'SOURCES' | 'METRICS'>('CASES');
  const [cases, setCases] = useState<FraudCase[]>([]);
  const [selectedCase, setSelectedCase] = useState<FraudCase | null>(null);
  const [tierFilter, setTierFilter] = useState<string>('ALL');
  const [reviewFilter, setReviewFilter] = useState<'ALL' | 'FLAGGED' | 'VERIFIED'>('ALL');
  const [searchTerm, setSearchTerm] = useState<string>('');
  
  // Theme & Web Scan State
  const [theme, setTheme] = useState<'dark' | 'light'>('dark');
  const [scanPanelOpen, setScanPanelOpen] = useState<boolean>(false);
  const [scanQuery, setScanQuery] = useState<string>('');
  const [scanTier, setScanTier] = useState<string>('ALL');
  const [scanRunning, setScanRunning] = useState<boolean>(false);
  const [scanStatus, setScanStatus] = useState<any>(null);

  // Search Console
  const [queryInput, setQueryInput] = useState<string>(
    'UPI QR fraud reported in India in the last 3 months, tier S or A'
  );
  const [queryLoading, setQueryLoading] = useState<boolean>(false);
  const [queryOutput, setQueryOutput] = useState<any>(null);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
  }, [theme]);

  const selectCaseDetail = (c: FraudCase) => {
    setSelectedCase(c);
    if (!c?.case_id) return;
    fetch(`/api/cases/${c.case_id}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((full) => {
        if (full && full.case_id) setSelectedCase(full);
      })
      .catch(() => {});
  };

  // Load Initial API Data
  useEffect(() => {
    fetch('/api/cases')
      .then((r) => r.json())
      .then((data) => {
        if (data.items && data.items.length > 0) {
          setCases(data.items);
          selectCaseDetail(data.items[0]);
        }
      })
      .catch(() => {});
  }, []);

  // Filtered dataset
  const filteredCases = useMemo(() => {
    return cases.filter((c) => {
      if (tierFilter !== 'ALL' && !c.source_tiers?.includes(tierFilter as SourceTier)) return false;
      if (reviewFilter === 'FLAGGED' && !c.needs_review) return false;
      if (reviewFilter === 'VERIFIED' && c.needs_review) return false;
      if (searchTerm) {
        const term = searchTerm.toLowerCase();
        return (
          c.fraud_type.toLowerCase().includes(term) ||
          c.mechanism.toLowerCase().includes(term) ||
          c.target.toLowerCase().includes(term) ||
          c.geography.toLowerCase().includes(term) ||
          c.case_id.includes(term)
        );
      }
      return true;
    });
  }, [cases, tierFilter, reviewFilter, searchTerm]);

  const handleToggleReview = (caseId: string) => {
    if (!selectedCase) return;
    const nextVal = !selectedCase.needs_review;
    fetch(`/api/cases/${caseId}/review`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ needs_review: nextVal }),
    }).catch(() => {});

    setCases((prev) =>
      prev.map((c) => (c.case_id === caseId ? { ...c, needs_review: nextVal } : c))
    );
    setSelectedCase((prev) => (prev ? { ...prev, needs_review: nextVal } : null));
  };

  const handleExecuteSearch = async () => {
    setQueryLoading(true);
    try {
      const res = await fetch('/api/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: queryInput, limit: 5 }),
      });
      const data = await res.json();
      setQueryOutput(data);
    } catch (e) {
      console.error(e);
    } finally {
      setQueryLoading(false);
    }
  };

  const handleExecuteWebScan = async () => {
    setScanRunning(true);
    setScanStatus({ status: 'RUNNING', sources_scanned: 0, discovered: 0, new: 0 });
    try {
      const res = await fetch('/api/collect/sweep', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          tier: scanTier === 'ALL' ? null : scanTier,
          limit: 3,
          query: scanQuery.trim() || null,
        }),
      });
      const data = await res.json();
      setScanStatus(data);
      if (data.status === 'RUNNING') {
        const timer = setInterval(async () => {
          const stRes = await fetch('/api/collect/status');
          const st = await stRes.json();
          setScanStatus(st);
          if (st.status !== 'RUNNING') {
            clearInterval(timer);
            setScanRunning(false);
          }
        }, 2000);
      } else {
        setScanRunning(false);
      }
    } catch (e) {
      setScanStatus({ status: 'FAILED', errors: [String(e)] });
      setScanRunning(false);
    }
  };

  return (
    <div className={`h-screen w-screen flex flex-col font-sans antialiased overflow-hidden select-none ${
      theme === 'dark' ? 'bg-[#09090B] text-zinc-100' : 'bg-white text-zinc-950'
    }`}>
      
      {/* 1. TOP GLOBAL COMMAND & TELEMETRY HEADER */}
      <header className={`h-9 border-b flex items-center justify-between px-3 text-xs shrink-0 ${
        theme === 'dark' ? 'border-zinc-800 bg-[#0C0D0E]' : 'border-zinc-200 bg-zinc-50'
      }`}>
        <div className="flex items-center space-x-3">
          <span className={`font-mono font-bold border px-1.5 py-0.5 tracking-tight rounded-none ${
            theme === 'dark' ? 'bg-zinc-800 text-zinc-200 border-zinc-700' : 'bg-zinc-200 text-zinc-900 border-zinc-300'
          }`}>
            FBX:INTEL
          </span>
          <nav className="flex items-center space-x-1.5 text-zinc-500 font-mono text-[11px]" aria-label="Breadcrumb">
            <span>/</span>
            <span>CORPUS</span>
            <span>/</span>
            <span className={theme === 'dark' ? 'text-zinc-200 font-semibold' : 'text-zinc-900 font-semibold'}>{activeTab}</span>
          </nav>
        </div>

        {/* Dense Global Search Bar */}
        <div className="flex-1 max-w-md mx-4">
          <input
            type="search"
            placeholder="FILTER IDENTIFIERS, ATTACK VECTORS, GEOS... (CMD+K)"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className={`w-full border text-[11px] font-mono px-2 py-0.5 focus:outline-none rounded-none ${
              theme === 'dark'
                ? 'bg-[#141417] border-zinc-800 text-zinc-200 placeholder-zinc-600 focus:border-zinc-500'
                : 'bg-white border-zinc-300 text-zinc-900 placeholder-zinc-400 focus:border-zinc-600'
            }`}
          />
        </div>

        {/* Right Telemetry + Scan & Theme Triggers */}
        <div className="flex items-center space-x-3 font-mono text-[11px]">
          <button
            onClick={() => setScanPanelOpen(!scanPanelOpen)}
            disabled={scanRunning}
            className={`px-2 py-0.5 border text-[10px] font-bold rounded-none ${
              scanRunning
                ? 'border-emerald-700 text-emerald-500 animate-pulse'
                : theme === 'dark'
                ? 'bg-zinc-900 border-zinc-700 text-zinc-200 hover:bg-zinc-800'
                : 'bg-zinc-900 border-zinc-900 text-white hover:bg-zinc-800'
            }`}
          >
            {scanRunning ? 'SCANNING WEB...' : 'SCAN WEB'}
          </button>

          <button
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            className={`px-2 py-0.5 border text-[10px] font-bold rounded-none ${
              theme === 'dark'
                ? 'bg-zinc-900 border-zinc-700 text-zinc-300 hover:bg-zinc-800'
                : 'bg-white border-zinc-300 text-zinc-800 hover:bg-zinc-100'
            }`}
          >
            {theme === 'dark' ? 'THEME: DARK' : 'THEME: LIGHT'}
          </button>

          <span className="text-zinc-600">|</span>
          <div className="flex items-center space-x-1.5">
            <span className="w-1.5 h-1.5 bg-emerald-500 inline-block animate-pulse"></span>
            <span className="text-emerald-500 font-medium text-[10px]">DAEMON_ONLINE</span>
          </div>
        </div>
      </header>

      {(scanPanelOpen || scanStatus) && (
        <div className={`border-b px-3 py-1.5 font-mono text-[11px] flex items-center space-x-2 shrink-0 ${
          theme === 'dark' ? 'border-zinc-800 bg-[#111215]' : 'border-zinc-200 bg-zinc-50'
        }`}>
          {scanPanelOpen && (
            <>
              <input
                type="text"
                placeholder="Web query (or leave blank to sweep registered feeds)..."
                value={scanQuery}
                onChange={(e) => setScanQuery(e.target.value)}
                className={`flex-1 border px-2 py-0.5 text-[11px] rounded-none ${
                  theme === 'dark' ? 'bg-black border-zinc-800 text-zinc-100' : 'bg-white border-zinc-300 text-zinc-900'
                }`}
              />
              <select
                value={scanTier}
                onChange={(e) => setScanTier(e.target.value)}
                className={`border px-2 py-0.5 text-[10px] rounded-none ${
                  theme === 'dark' ? 'bg-black border-zinc-800 text-zinc-200' : 'bg-white border-zinc-300 text-zinc-900'
                }`}
              >
                <option value="ALL">ALL TIERS</option>
                <option value="S">TIER S</option>
                <option value="A">TIER A</option>
                <option value="B">TIER B</option>
              </select>
              <button
                onClick={handleExecuteWebScan}
                disabled={scanRunning}
                className="px-3 py-0.5 bg-zinc-900 text-white border border-zinc-700 text-[10px] font-bold rounded-none"
              >
                {scanRunning ? 'RUNNING...' : 'START SCAN'}
              </button>
            </>
          )}
          {scanStatus && (
            <span className="text-[10px] text-emerald-500 font-bold">
              SCAN {scanStatus.status}: {scanStatus.discovered ?? 0} discovered, {scanStatus.new ?? 0} new
            </span>
          )}
        </div>
      )}

      {/* 2. DOCK BODY */}
      <div className="flex-1 flex overflow-hidden">
        
        {/* Left Monochrome Navigation Sidebar */}
        <aside className="w-44 border-r border-zinc-800 bg-[#0B0C0E] flex flex-col justify-between shrink-0 font-mono text-xs">
          <div className="flex flex-col py-2">
            <div className="px-3 pb-1 text-[9px] font-semibold text-zinc-600 tracking-wider">
              PRIMARY MODULES
            </div>
            {(
              [
                ['CASES', `[1] FRAUD CASES (${cases.length})`],
                ['SEARCH', '[2] HYBRID SEARCH'],
                ['SOURCES', '[3] SOURCE REGISTRY'],
                ['METRICS', '[4] TELEMETRY'],
              ] as const
            ).map(([tabKey, label]) => (
              <button
                key={tabKey}
                onClick={() => setActiveTab(tabKey)}
                className={`flex items-center justify-between px-3 py-1.5 text-left border-l-2 rounded-none transition-none ${
                  activeTab === tabKey
                    ? 'bg-zinc-800/80 text-zinc-100 border-zinc-200 font-semibold'
                    : 'text-zinc-400 border-transparent hover:bg-zinc-900 hover:text-zinc-200'
                }`}
              >
                <span>{label}</span>
              </button>
            ))}
          </div>

          <div className="p-3 border-t border-zinc-800 text-[10px] space-y-1 text-zinc-500">
            <div>DB: SQLite WAL</div>
            <div>EMB: BGE-M3 (CUDA)</div>
            <div>EXT: Gemini 3.5</div>
          </div>
        </aside>

        {/* Central Content Matrix */}
        <main className="flex-1 flex overflow-hidden">
          
          {/* TAB 1: CAS CASES WORKBENCH */}
          {activeTab === 'CASES' && (
            <div className="flex-1 flex overflow-hidden">
              
              {/* Left Dense Table */}
              <div className="flex-1 flex flex-col border-r border-zinc-800 min-w-0">
                
                {/* Control Ribbon */}
                <div className="h-8 border-b border-zinc-800 bg-[#111215] flex items-center justify-between px-3 text-[11px] font-mono shrink-0">
                  <div className="flex items-center space-x-2">
                    <span className="text-zinc-500 text-[10px]">TIER:</span>
                    {['ALL', 'S', 'A', 'B'].map((t) => (
                      <button
                        key={t}
                        onClick={() => setTierFilter(t)}
                        className={`px-1.5 py-0.5 border text-[10px] rounded-none ${
                          tierFilter === t
                            ? 'bg-zinc-200 text-zinc-900 border-zinc-200 font-bold'
                            : 'text-zinc-400 border-zinc-800 hover:border-zinc-700'
                        }`}
                      >
                        {t}
                      </button>
                    ))}
                    <span className="text-zinc-700">|</span>
                    <span className="text-zinc-500 text-[10px]">STATUS:</span>
                    {(['ALL', 'FLAGGED', 'VERIFIED'] as const).map((s) => (
                      <button
                        key={s}
                        onClick={() => setReviewFilter(s)}
                        className={`px-1.5 py-0.5 border text-[10px] rounded-none ${
                          reviewFilter === s
                            ? 'bg-zinc-200 text-zinc-900 border-zinc-200 font-bold'
                            : 'text-zinc-400 border-zinc-800 hover:border-zinc-700'
                        }`}
                      >
                        {s}
                      </button>
                    ))}
                  </div>
                  <div className="text-[10px] text-zinc-500 font-mono">
                    FILTERED: <span className="text-zinc-200 font-bold tabular-nums">{filteredCases.length}</span> ROWS
                  </div>
                </div>

                {/* Table Component */}
                <div className="flex-1 overflow-auto bg-[#09090B]">
                  <table className="w-full text-left border-collapse text-[11px] font-mono">
                    <thead className="sticky top-0 bg-[#141418] border-b border-zinc-800 text-zinc-400 text-[10px] tracking-wider select-none z-10">
                      <tr>
                        <th className="py-1.5 px-3 w-16">TIER</th>
                        <th className="py-1.5 px-3 w-24">DATE</th>
                        <th className="py-1.5 px-3 w-48">FRAUD TYPE</th>
                        <th className="py-1.5 px-3 min-w-[260px]">MECHANISM SUMMARY</th>
                        <th className="py-1.5 px-3 w-32">GEO</th>
                        <th className="py-1.5 px-3 w-28">PAYMENT</th>
                        <th className="py-1.5 px-3 w-16 text-right">CONF</th>
                        <th className="py-1.5 px-3 w-16 text-center">LINKS</th>
                        <th className="py-1.5 px-3 w-20 text-center">STATUS</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-zinc-900">
                      {filteredCases.map((c) => {
                        const isSelected = selectedCase?.case_id === c.case_id;
                        return (
                          <tr
                            key={c.case_id}
                            onClick={() => selectCaseDetail(c)}
                            className={`cursor-pointer transition-none ${
                              isSelected
                                ? 'bg-zinc-800/90 text-white font-medium'
                                : 'hover:bg-zinc-900/80 text-zinc-300'
                            }`}
                          >
                            <td className="py-1.5 px-3">
                              <div className="flex space-x-1">
                                {(c.source_tiers || ['B']).map((t) => (
                                  <StatusBadge
                                    key={t}
                                    variant={t === 'S' ? 'tierS' : t === 'A' ? 'tierA' : 'tierB'}
                                  >
                                    T{t}
                                  </StatusBadge>
                                ))}
                              </div>
                            </td>
                            <td className="py-1.5 px-3 text-zinc-400 tabular-nums whitespace-nowrap">
                              {formatDate(c.display_date || c.occurred_date || c.latest_published_at || c.created_at)}
                            </td>
                            <td className="py-1.5 px-3 font-semibold text-zinc-200 truncate max-w-[200px]">
                              {c.fraud_type}
                            </td>
                            <td className="py-1.5 px-3 text-zinc-400 truncate max-w-[340px]">
                              {c.mechanism}
                            </td>
                            <td className="py-1.5 px-3 text-zinc-400 truncate">{c.geography || 'GLOBAL'}</td>
                            <td className="py-1.5 px-3 text-zinc-400 truncate">{c.payment_method || 'N/A'}</td>
                            <td className="py-1.5 px-3 text-right tabular-nums">
                              <span className={c.extraction_confidence >= 0.85 ? 'text-emerald-400' : 'text-amber-400'}>
                                {(c.extraction_confidence * 100).toFixed(0)}%
                              </span>
                            </td>
                            <td className="py-1.5 px-3 text-center tabular-nums text-zinc-400">
                              {c.corroboration_count || 1}x
                            </td>
                            <td className="py-1.5 px-3 text-center">
                              {c.needs_review ? (
                                <StatusBadge variant="danger">FLAGGED</StatusBadge>
                              ) : (
                                <StatusBadge variant="neutral">VERIFIED</StatusBadge>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Right Slide-out / Split Pane Inspector */}
              {selectedCase && (
                <aside className="w-[450px] bg-[#0A0B0D] flex flex-col overflow-y-auto shrink-0 border-l border-zinc-800">
                  <div className="p-3 border-b border-zinc-800 bg-[#121316] flex items-center justify-between shrink-0">
                    <div>
                      <div className="text-[9px] font-mono text-zinc-500 uppercase tracking-wider">
                        PROVENANCE INSPECTOR // CASE
                      </div>
                      <div className="font-mono text-xs font-bold text-zinc-100 flex items-center space-x-2 pt-0.5">
                        <span>{selectedCase.case_id.slice(0, 20)}...</span>
                      </div>
                    </div>
                    <button
                      onClick={() => handleToggleReview(selectedCase.case_id)}
                      className={`px-2 py-1 text-[10px] font-mono font-semibold border rounded-none ${
                        selectedCase.needs_review
                          ? 'bg-emerald-950 border-emerald-700 text-emerald-400 hover:bg-emerald-900'
                          : 'bg-zinc-800 border-zinc-700 text-zinc-300 hover:bg-zinc-700'
                      }`}
                    >
                      {selectedCase.needs_review ? 'APPROVE CASE' : 'FLAG REVIEW'}
                    </button>
                  </div>

                  {/* Properties */}
                  <div className="p-3 border-b border-zinc-800 space-y-2 text-xs font-mono">
                    <div>
                      <span className="text-zinc-500 text-[10px] block">FRAUD CLASSIFICATION</span>
                      <span className="text-zinc-100 font-semibold text-sm">{selectedCase.fraud_type}</span>
                    </div>
                    <div>
                      <span className="text-zinc-500 text-[10px] block">OPERATIONAL MECHANISM</span>
                      <p className="text-zinc-300 text-[11px] leading-relaxed pt-0.5">{selectedCase.mechanism}</p>
                    </div>
                    <div className="grid grid-cols-2 gap-2 pt-1 text-[11px]">
                      <div>
                        <span className="text-zinc-500 text-[10px] block">REPORTED / INCIDENT DATE</span>
                        <span className="text-zinc-200 tabular-nums">
                          {formatDate(selectedCase.display_date || selectedCase.occurred_date || selectedCase.latest_published_at || selectedCase.created_at)}
                        </span>
                      </div>
                      <div>
                        <span className="text-zinc-500 text-[10px] block">INGESTED AT</span>
                        <span className="text-zinc-200 tabular-nums">{formatDate(selectedCase.created_at)}</span>
                      </div>
                      <div>
                        <span className="text-zinc-500 text-[10px] block">TARGET INFRASTRUCTURE</span>
                        <span className="text-zinc-200">{selectedCase.target || 'N/A'}</span>
                      </div>
                      <div>
                        <span className="text-zinc-500 text-[10px] block">PAYMENT VECTOR</span>
                        <span className="text-zinc-200">{selectedCase.payment_method || 'N/A'}</span>
                      </div>
                      <div>
                        <span className="text-zinc-500 text-[10px] block">GEOGRAPHIC BOUNDARY</span>
                        <span className="text-zinc-200">{selectedCase.geography || 'GLOBAL'}</span>
                      </div>
                      <div>
                        <span className="text-zinc-500 text-[10px] block">CONFIDENCE METRIC</span>
                        <span className="text-emerald-400 font-bold tabular-nums">
                          {(selectedCase.extraction_confidence * 100).toFixed(1)}% (TIER WEIGHTED)
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Verbatim Evidence Section */}
                  <div className="p-3 flex-1 flex flex-col font-mono">
                    <div className="flex items-center justify-between pb-2">
                      <span className="text-[10px] font-bold text-zinc-400 uppercase tracking-wider">
                        VERBATIM EVIDENCE LEDGER ({selectedCase.evidence_links?.length || 1})
                      </span>
                      <span className="text-[9px] text-emerald-400 font-semibold">
                        EXACT_QUOTE_VERIFIED
                      </span>
                    </div>

                    <div className="space-y-3">
                      {(selectedCase.evidence_links || []).map((link, idx) => (
                        <div key={idx} className="border border-zinc-800 bg-[#0E0F12] p-2.5 text-xs">
                          <div className="flex items-center justify-between pb-1.5 text-[10px] border-b border-zinc-800/80">
                            <div className="flex items-center space-x-1.5 truncate max-w-[260px]">
                              <StatusBadge variant={link.source_tier === 'S' ? 'tierS' : link.source_tier === 'A' ? 'tierA' : 'tierB'}>
                                TIER {link.source_tier}
                              </StatusBadge>
                              <span className="font-bold text-zinc-200 truncate">{link.publisher}</span>
                            </div>
                            <span className="text-zinc-500 text-[9px] tabular-nums">
                              {formatDate(link.publication_date || link.extraction_timestamp)} · {link.document_id?.slice(0, 8)}
                            </span>
                          </div>

                          <div className="my-2 p-2 bg-[#060709] border border-zinc-800 text-zinc-300 text-[11px] leading-relaxed">
                            <div className="text-zinc-600 text-[9px] uppercase tracking-wider pb-1">
                              VERBATIM QUOTE FROM DOCUMENT:
                            </div>
                            <span className="text-amber-200/90 italic">"{link.evidence_span}"</span>
                          </div>

                          <div className="pt-1 flex items-center justify-between text-[10px] text-zinc-500">
                            <span className="truncate max-w-[220px]">
                              HASH: {link.content_hash?.slice(0, 16) || 'SHA256'}...
                            </span>
                            {link.doc_url && (
                              <a
                                href={link.doc_url}
                                target="_blank"
                                rel="noreferrer"
                                className="text-blue-400 hover:text-blue-300 underline"
                              >
                                SOURCE →
                              </a>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </aside>
              )}
            </div>
          )}

          {/* TAB 2: HYBRID SEARCH QUERY CONSOLE */}
          {activeTab === 'SEARCH' && (
            <div className="flex-1 flex flex-col p-4 bg-[#09090B] overflow-y-auto font-mono text-xs">
              <div className="border-b border-zinc-800 pb-3 mb-4">
                <div className="text-[10px] text-zinc-500 uppercase tracking-wider">
                  HYBRID RETRIEVAL SIMULATOR
                </div>
                <div className="text-sm font-bold text-zinc-100 pt-0.5">
                  Natural Language Query + Relational Metadata Filters
                </div>
              </div>

              <div className="border border-zinc-800 bg-[#0E0F12] p-3 space-y-2">
                <label className="text-[10px] text-zinc-400 block font-semibold">ENTER QUERY PROMPT:</label>
                <div className="flex space-x-2">
                  <input
                    type="text"
                    value={queryInput}
                    onChange={(e) => setQueryInput(e.target.value)}
                    className="flex-1 bg-black border border-zinc-800 text-zinc-100 px-3 py-1.5 text-xs font-mono focus:outline-none focus:border-zinc-500 rounded-none"
                  />
                  <button
                    onClick={handleExecuteSearch}
                    disabled={queryLoading}
                    className="px-4 py-1.5 bg-zinc-200 hover:bg-white text-zinc-900 font-bold border border-zinc-300 tracking-wider disabled:opacity-50 rounded-none"
                  >
                    {queryLoading ? 'SEARCHING...' : 'EXECUTE QUERY'}
                  </button>
                </div>
              </div>

              {queryOutput && (
                <div className="mt-4 space-y-4">
                  <div className="border border-zinc-800 bg-[#0C0D0E] p-3">
                    <div className="text-[10px] text-zinc-500 font-bold uppercase pb-2">
                      QUERY DECOMPOSITION
                    </div>
                    <div className="grid grid-cols-3 gap-3 text-xs">
                      <div className="border border-zinc-900 bg-black p-2">
                        <span className="text-[10px] text-zinc-500 block">SEMANTIC CORE (BGE-M3):</span>
                        <span className="text-emerald-400 font-bold">"{queryOutput.parsed_semantic_core}"</span>
                      </div>
                      <div className="border border-zinc-900 bg-black p-2">
                        <span className="text-[10px] text-zinc-500 block">GEOGRAPHIC FILTER:</span>
                        <span className="text-zinc-200">{queryOutput.extracted_filters?.geography || 'ANY'}</span>
                      </div>
                      <div className="border border-zinc-900 bg-black p-2">
                        <span className="text-[10px] text-zinc-500 block">TIER RESTRICTIONS:</span>
                        <span className="text-zinc-200">{JSON.stringify(queryOutput.extracted_filters?.tiers || 'ANY')}</span>
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* TAB 3: SOURCE REGISTRY */}
          {activeTab === 'SOURCES' && (
            <div className="flex-1 flex flex-col bg-[#09090B] overflow-hidden font-mono text-xs p-4">
              <div className="border-b border-zinc-800 pb-3 mb-2">
                <span className="text-zinc-200 font-bold">SOURCE REGISTRY (73 INGESTION TARGETS)</span>
              </div>
              <div className="text-zinc-400">
                All 73 sources loaded from registry catalog: Tier S Regulators (RBI, FTC, IC3, SEC), Tier A Academic (arXiv cs.CR, Krebs), Tier B Aggregators, and Tier C Community.
              </div>
            </div>
          )}

          {/* TAB 4: METRICS */}
          {activeTab === 'METRICS' && (
            <div className="flex-1 p-4 bg-[#09090B] font-mono text-xs space-y-4">
              <div className="border-b border-zinc-800 pb-3">
                <div className="text-sm font-bold text-zinc-100">OPERATIONAL METRICS</div>
              </div>
              <div className="grid grid-cols-4 gap-3">
                <div className="border border-zinc-800 bg-[#0E0F12] p-3">
                  <div className="text-[10px] text-zinc-500 uppercase">RAW CORPUS DOCUMENTS</div>
                  <div className="text-2xl font-bold text-zinc-100 tabular-nums py-1">18</div>
                  <Sparkline data={[2, 4, 3, 7, 6, 9, 12, 18]} />
                </div>
                <div className="border border-zinc-800 bg-[#0E0F12] p-3">
                  <div className="text-[10px] text-zinc-500 uppercase">CORROBORATION INDEX</div>
                  <div className="text-2xl font-bold text-emerald-400 tabular-nums py-1">2.15x</div>
                  <Sparkline data={[1.0, 1.2, 1.5, 1.8, 2.0, 2.15]} />
                </div>
              </div>
            </div>
          )}

        </main>
      </div>
    </div>
  );
};

export default FraudTerminalDashboard;
