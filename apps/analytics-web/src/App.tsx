import { BarChart3, CheckCircle2, ChevronDown, Database, PanelLeftClose } from 'lucide-react';
import { useEffect, useState } from 'react';

import { getHealth, getLocalDataset } from './api';
import { ConnectWorkspace } from './connect/ConnectWorkspace';
import { isConnectReturn } from './connect/productRunFlow';
import { GovernedWorkspace } from './governed/GovernedWorkspace';
import { DataSourcesPanel, Notice } from './local/LocalViews';
import type { HealthResponse, LocalDataset } from './types';

const VIEW_LABEL: Record<string, string> = { governed: 'Governed analysis', connect: 'Connect a warehouse', sources: 'Data sources' };

export function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  // Coming back from Snowflake's sign-in lands on /connect/review/<id>: open the Connect view there, not the default one.
  const [view, setView] = useState<'governed' | 'connect' | 'sources'>(() =>
    isConnectReturn(window.location.pathname, window.location.search) ? 'connect' : 'governed',
  );

  const [dataset, setDataset] = useState<LocalDataset | null>(null);
  // The local DuckDB click-through says so in /health. It serves only the governed routes, so the other screens explain that instead of failing.
  const local = health?.mode?.startsWith('local') === true;

  useEffect(() => {
    getHealth().then(setHealth).catch(() => setHealth(null));
  }, []);

  useEffect(() => {
    if (!local) return;
    getLocalDataset().then(setDataset).catch(() => setDataset(null));
  }, [local]);

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark"><BarChart3 size={18} /></div>
          <div><strong>KoraIQ</strong><span>Analytics</span></div>
        </div>
        <nav aria-label="Analytics navigation">
          <button className={view === 'governed' ? 'nav-item active' : 'nav-item'} title="Governed analysis" onClick={() => setView('governed')}><CheckCircle2 size={17} />Governed</button>
          <button className={view === 'connect' ? 'nav-item active' : 'nav-item'} title="Connect a warehouse" onClick={() => setView('connect')}><Database size={17} />Connect</button>
          <button className={view === 'sources' ? 'nav-item active' : 'nav-item'} title="Data sources" onClick={() => setView('sources')}><Database size={17} />Data sources</button>
        </nav>
        <div className="sidebar-bottom">
          <div className="source-state">
            <span className={health?.status === 'ready' || health?.status === 'ok' ? 'status-dot ready' : 'status-dot'} />
            <div><strong>{local ? (dataset?.name.split(' (')[0] ?? 'Local DuckDB') : 'Commerce demo'}</strong><span>{local ? 'Local click-through' : (health?.status ?? 'Checking API')}</span></div>
          </div>
          <button className="icon-button" title="Collapse sidebar"><PanelLeftClose size={17} /></button>
        </div>
      </aside>

      <main>
        <header className="topbar">
          <div><span className="eyebrow">{VIEW_LABEL[view]}</span><h1>{local ? (dataset?.name.split(' (')[0] ?? 'Local DuckDB') : 'Commerce overview'}</h1></div>
          <button className="dataset-button"><Database size={15} />{local ? 'DuckDB (local)' : 'Sales orders (synthetic)'}{!local && <ChevronDown size={14} />}</button>
        </header>

        {view === 'sources' ? (local ? <DataSourcesPanel dataset={dataset} /> : <Notice title="Data sources" action={{ label: 'Connect a warehouse', onClick: () => setView('connect') }}>Connected warehouses are set up on the Connect screen. This screen does not list them yet.</Notice>)
          : view === 'connect' ? (local
            ? <Notice title="Connecting a warehouse is not available here" action={{ label: 'Open Governed', onClick: () => setView('governed') }}>This local click-through reads a DuckDB dataset on this computer. Connecting Databricks or Snowflake needs live warehouse connections, which it does not make.</Notice>
            : <ConnectWorkspace />)
          : <GovernedWorkspace checkForDemo={!local} suggestFollowUps={!(local && dataset && !dataset.live_model)} followUpDimensions={local && dataset ? dataset.dimensions.map((d) => d.name) : undefined} suggestions={local && dataset && !dataset.live_model ? [...dataset.questions, ...(dataset.standard_questions ?? [])] : []} />}
      </main>
    </div>
  );
}
