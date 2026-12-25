// "How this answer was made": the steps behind one answer in plain words, built only from what the answer itself carries (its evidence, result and claims).
// Nothing here is invented: a step is listed only when the answer holds what it needs, and it says what happened, never what a model "thought".
import { prettyLabel, scopePhrases } from './story';
import type { AnswerOutcome } from './types';
import { columnLabels, groundClaim } from './workflow';

export interface MadeStep {
  title: string;
  text: string;
}

const list = (ids: string[]) => ids.map((id) => prettyLabel(id)).join(' and ');

export function howAnswerWasMade(answer: AnswerOutcome, context: { question?: string; reading?: string } = {}): MadeStep[] {
  const steps: MadeStep[] = [];
  const evidence = answer.evidence;
  if (context.question) steps.push({ title: 'You asked', text: context.question });

  const measure = list(evidence.metric_ids);
  const grouping = evidence.dimension_ids.length > 0 ? `, grouped by ${list(evidence.dimension_ids).toLowerCase()}` : '';
  if (context.reading) steps.push({ title: 'Read as', text: `${context.reading.replace(/[.\s]+$/, '')}. You confirmed this before anything ran.` });
  else if (measure) steps.push({ title: 'Read as', text: `${measure}${grouping}.` });

  if (evidence.semantic_contract_version) {
    steps.push({ title: 'Defined by', text: `The certified definitions, version ${evidence.semantic_contract_version}. The measure and the grouping are named in that contract, not guessed.` });
  }

  const asked = scopePhrases(evidence.filters);
  const always = scopePhrases(evidence.limits);
  steps.push({
    title: 'Limited to',
    text: [
      asked.length > 0 ? `From your question: ${asked.join('; ')}.` : 'Nothing from your question (no filter or time period).',
      always.length > 0 ? `Always, for this metric: ${always.join('; ')}.` : '',
    ].filter(Boolean).join(' '),
  });

  steps.push({ title: 'Checked and run', text: 'Policy and cost checks passed first. The deterministic compiler then built one read-only query from the validated request; no model wrote it.' });

  const rows = answer.result?.row_count;
  if (rows !== undefined) {
    const fingerprint = evidence.result_fingerprint ? ` Result fingerprint ${evidence.result_fingerprint.slice(0, 12)}, so the same question can be replayed and compared.` : '';
    steps.push({ title: 'Came back', text: `${rows} ${rows === 1 ? 'row' : 'rows'}.${fingerprint}` });
  }

  if (answer.explanation_status === 'evidence_only') {
    steps.push({ title: 'Explained', text: 'No sentence could be verified against the result, so only the evidence is shown.' });
  } else if (answer.claims.length > 0) {
    const labels = columnLabels(answer);
    const verified = answer.claims.filter((claim) => groundClaim(claim, answer.result, labels).grounded).length;
    steps.push({ title: 'Explained', text: `${verified} of ${answer.claims.length} ${answer.claims.length === 1 ? 'statement' : 'statements'} checked against the result in your browser.` });
  }

  for (const assumption of answer.assumptions) steps.push({ title: 'Assumed', text: assumption });
  return steps;
}
