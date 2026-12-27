import type { OperationalAsset } from './types'

/** What made a displayed forecast number, in plain words. */
export const FORECAST_METHOD: Record<string, { label: string; hint: string }> = {
  persistence: {
    label: 'No change',
    hint: "Today's official flow carried forward. No other method has beaten it here yet.",
  },
  physics_routing: {
    label: 'Upstream routing',
    hint: 'Flow at the upstream stations carried down. It beat "no change" on past official readings.',
  },
  xgboost: {
    label: 'XGBoost model',
    hint: 'Trained model. It beat "no change" on past official readings.',
  },
  blend: {
    label: 'Model + no change',
    hint: "Average of the trained model and today's flow. It beat both on past official readings.",
  },
}

/** Where the comparison came from (model assets only). */
export const GATE_EVIDENCE: Record<string, string> = {
  live: 'Checked on forecasts it really issued',
  replay: 'Checked by replaying the model on past days',
  none: 'Model not yet checked on official readings here',
}

/**
 * Latest official reading of the same flow the forecast is for (backend:
 * ml/targets.flow_baseline_cusecs). Reservoirs forecast their release; every
 * other station forecasts river flow, which IRSA reports as inflow.
 */
export function todayFlow(asset?: OperationalAsset): number | null {
  if (!asset) return null
  const { current_discharge: discharge, current_inflow: inflow, current_outflow: outflow } = asset
  const order = asset.asset_type === 'reservoir' ? [outflow, discharge, inflow] : [discharge, inflow, outflow]
  return order.find((flow) => flow) ?? null
}
