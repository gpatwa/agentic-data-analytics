// Screens for the local DuckDB click-through (the API says so in /health). That stack serves only the governed routes over one DuckDB dataset, so the screens that need
// anything else say so plainly instead of failing with a 404, and Data sources lists the dataset that is actually loaded.
import { CircleAlert, Database } from 'lucide-react';
import type { ReactNode } from 'react';

import type { LocalDataset } from '../types';

export function Notice({ title, children, action }: { title: string; children: ReactNode; action?: { label: string; onClick: () => void } }) {
  return (
    <section className="local-notice" data-view="local-notice">
      <CircleAlert size={22} />
      <h2>{title}</h2>
      <p>{children}</p>
      {action && <button onClick={action.onClick}>{action.label}</button>}
    </section>
  );
}

export function DataSourcesPanel({ dataset }: { dataset: LocalDataset | null }) {
  if (!dataset) return <section className="local-notice" data-view="data-sources"><Database size={22} /><h2>Loading the dataset</h2></section>;
  return (
    <section className="sources" data-view="data-sources">
      <div className="panel">
        <div className="panel-heading"><div><Database size={17} /><h2>{dataset.name}</h2></div><span>{dataset.engine}</span></div>
        <div className="sources-body">
          {dataset.note && <p className="sources-note">{dataset.note}</p>}
          <p className="sources-note">This is the one dataset loaded in this local click-through. It reads files on this computer and nothing leaves it.</p>
          <h3>Tables ({dataset.tables.length})</h3>
          <ul className="chip-list">{dataset.tables.map((name) => <li key={name}>{name}</li>)}</ul>
          <h3>Metrics ({dataset.metrics.length})</h3>
          <ul className="def-list">{dataset.metrics.map((m) => <li key={m.id}><span>{m.name}</span><small>{m.certification}</small></li>)}</ul>
          <h3>Dimensions ({dataset.dimensions.length})</h3>
          <ul className="chip-list">{dataset.dimensions.map((d) => <li key={d.id}>{d.name}</li>)}</ul>
          <h3>{dataset.live_model ? 'Questions' : `Questions with a recorded reply (${dataset.questions.length})`}</h3>
          {dataset.live_model
            ? <p className="sources-note">A live model answers what you type on the Governed screen.</p>
            : <><p className="sources-note">The model here replays recorded replies, so only these are answered; anything else is refused.</p>
              <ul className="q-list">{dataset.questions.map((q) => <li key={q}>{q}</li>)}</ul></>}
          <h3>Answer paths</h3>
          <p className="sources-note">{dataset.certified_only
            ? 'Certified answers only: a question no certified definition covers is refused.'
            : 'Standard answers are on (the default): a question no certified definition covers gets a standard answer, where the model writes the query. It is labelled not certified and shows its query.'}</p>
          {!dataset.certified_only && !dataset.live_model && (dataset.standard_questions ?? []).length > 0 && (
            <ul className="q-list">{dataset.standard_questions!.map((q) => <li key={q}>{q}</li>)}</ul>
          )}
        </div>
      </div>
    </section>
  );
}
