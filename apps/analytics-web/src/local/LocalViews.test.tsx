import assert from 'node:assert/strict';
import { test } from 'node:test';

import { renderToStaticMarkup } from 'react-dom/server';

import type { LocalDataset } from '../types';
import { DataSourcesPanel, Notice } from './LocalViews';

const dataset: LocalDataset = {
  name: 'Online Retail II (real UK retail transactions)',
  engine: 'DuckDB (local files)',
  note: 'Certified for DuckDB only.',
  tables: ['online_retail_ii'],
  metrics: [{ id: 'sales_amount', name: 'Sales amount', certification: 'certified' }],
  dimensions: [{ id: 'country', name: 'Country' }],
  questions: ['What is our total sales amount?'],
  live_model: false,
};

test('data sources lists the loaded dataset, its tables, metrics, dimensions and the questions with a recorded reply', () => {
  const html = renderToStaticMarkup(<DataSourcesPanel dataset={dataset} />);
  assert.match(html, /data-view="data-sources"/);
  assert.match(html, /DuckDB \(local files\)/);
  assert.match(html, /online_retail_ii/);
  assert.match(html, /Sales amount/);
  assert.match(html, /Country/);
  assert.match(html, /What is our total sales amount\?/);
  assert.match(html, /only these are answered/);
});

test('with a live model, data sources does not claim a fixed list of questions', () => {
  const html = renderToStaticMarkup(<DataSourcesPanel dataset={{ ...dataset, live_model: true, questions: [] }} />);
  assert.match(html, /A live model answers what you type/);
  assert.doesNotMatch(html, /only these are answered/);
});

test('data sources says it is loading while the dataset has not arrived', () => {
  assert.match(renderToStaticMarkup(<DataSourcesPanel dataset={null} />), /Loading the dataset/);
});

test('a notice shows its title, text and the button that leads to a working screen', () => {
  const html = renderToStaticMarkup(<Notice title="Not here" action={{ label: 'Open Governed', onClick() {} }}>Use Governed.</Notice>);
  assert.match(html, /data-view="local-notice"/);
  assert.match(html, /Not here/);
  assert.match(html, /Use Governed\./);
  assert.match(html, /<button>Open Governed<\/button>/);
});
