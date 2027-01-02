// Tipurile lotului „finanțatori și fonduri fixe” (surse finanțate, fond de imobilizări, cifre de control).

export interface Funder {
  id: string;
  code: string;
  name: string;
  donor_id: string | null;
  is_active: boolean;
}

export interface FfxLine {
  id: string;
  fixed_asset_id: string | null;
  funder_id: string | null;
  currency: string | null;
  description: string;
  amount: string;
}

export interface FfxEntry {
  entry_date: string;
  debit_account: string;
  credit_account: string;
  amount: string;
  currency: string | null;
  currency_amount: string | null;
  description: string | null;
}

export interface FfxDocument {
  id: string;
  document_id: string;
  doc_number: string | null;
  kind: string;
  kind_label: string;
  doc_date: string;
  status: "posted" | "cancelled";
  funder_id: string | null;
  funder_code: string | null;
  fixed_asset_id: string | null;
  asset_name: string | null;
  currency: string | null;
  currency_amount: string | null;
  rate: string | null;
  amount: string;
  received_amount: string | null;
  book_amount: string | null;
  source_account: string | null;
  period_year: number | null;
  period_month: number | null;
  note: string | null;
  lines: FfxLine[];
  entries: FfxEntry[];
}

export interface RevaluationRow {
  funder_id: string;
  funder_code: string;
  currency: string;
  currency_balance: string;
  book_mdl: string;
  rate: string;
  revalued_mdl: string;
  difference: string;
  debit_account: string;
  credit_account: string;
}

export interface RevaluationPlan {
  year: number;
  month: number;
  entry_date: string;
  rows: RevaluationRow[];
  errors: string[];
  total: string;
  existing_document_id: string | null;
}

export interface AmortizationRow {
  fixed_asset_id: string;
  inventory_no: string;
  name: string;
  initial_cost: string;
  depreciation_rate: string | null;
  accumulated_before: string;
  amount: string;
  error: string | null;
}

export interface AmortizationPlan {
  year: number;
  month: number;
  entry_date: string;
  rows: AmortizationRow[];
  total: string;
  errors: string[];
  existing_document_id: string | null;
}

export interface ControlCheck {
  code: string;
  label: string;
  left: string;
  right: string;
  difference: string;
  ok: boolean;
  detail: string;
}

export interface ControlFigures {
  as_of: string;
  ok: boolean;
  book_value: string;
  fund: string;
  threshold: string;
  checks: ControlCheck[];
  assets: {
    id: string;
    inventory_no: string;
    name: string;
    initial_cost: string;
    accumulated: string;
    book_value: string;
    fund: string;
    difference: string;
    ok: boolean;
  }[];
  funders: {
    id: string;
    code: string;
    name: string;
    source_balance: string;
    currency_holdings: { currency: string; currency_balance: string; mdl_balance: string }[];
  }[];
}

export interface ThresholdWarning {
  line_no: number;
  description: string | null;
  amount: string;
  threshold: string;
  account: string;
  message: string;
  proposal: string;
}
