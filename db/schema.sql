CREATE TABLE IF NOT EXISTS cows (
    cow_id TEXT PRIMARY KEY,
    parity INTEGER,
    is_core_250d BOOLEAN NOT NULL DEFAULT FALSE,
    exclusion_flag TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS milk_model_records (
    cow_id TEXT NOT NULL REFERENCES cows (cow_id) ON DELETE CASCADE,
    record_date DATE NOT NULL,
    dim DOUBLE PRECISION,
    parity INTEGER,
    segment_id TEXT NOT NULL,
    fit_status TEXT,
    fit_method TEXT,
    fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    fallback_reason TEXT,
    d_wood_all_data DOUBLE PRECISION,
    residual_wood_all_data DOUBLE PRECISION,
    pred_wood_random_slope DOUBLE PRECISION,
    residual_wood_random_slope DOUBLE PRECISION,
    dim_alignment_status TEXT,
    model_group_id TEXT,
    is_outlier BOOLEAN NOT NULL DEFAULT FALSE,
    daily_milk DOUBLE PRECISION,
    thi_mean DOUBLE PRECISION,
    pred_quad DOUBLE PRECISION,
    residual_quad DOUBLE PRECISION,
    pred_wood DOUBLE PRECISION,
    gap_days INTEGER,
    outlier_reason TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT milk_model_records_cow_date_segment_key
        UNIQUE (cow_id, record_date, segment_id)
);

CREATE INDEX IF NOT EXISTS milk_model_records_cow_id_idx
    ON milk_model_records (cow_id);
CREATE INDEX IF NOT EXISTS milk_model_records_record_date_idx
    ON milk_model_records (record_date);
CREATE INDEX IF NOT EXISTS milk_model_records_fit_status_idx
    ON milk_model_records (fit_status);

CREATE TABLE IF NOT EXISTS audit_summary (
    key TEXT PRIMARY KEY,
    comfort_threshold TEXT,
    quadratic_grouping TEXT,
    wood_curve TEXT,
    wood_parameter_constraints JSONB NOT NULL DEFAULT '{}'::JSONB,
    fit_status_thresholds JSONB NOT NULL DEFAULT '{}'::JSONB,
    core_250d_coverage JSONB NOT NULL DEFAULT '{}'::JSONB,
    fit_status_distribution JSONB NOT NULL DEFAULT '{}'::JSONB,
    fit_method_distribution JSONB NOT NULL DEFAULT '{}'::JSONB,
    fallback_reason_distribution JSONB NOT NULL DEFAULT '{}'::JSONB,
    health_summary JSONB NOT NULL DEFAULT '[]'::JSONB,
    comfort_rmse_top10 JSONB NOT NULL DEFAULT '[]'::JSONB,
    model_diff_rmse_top10 JSONB NOT NULL DEFAULT '[]'::JSONB,
    cross_parity_missing_early_cows JSONB NOT NULL DEFAULT '[]'::JSONB,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS thi_step4_metrics (
    cohort TEXT NOT NULL CHECK (cohort IN ('legacy', 'cleaned_all', 'core_herd')),
    metric TEXT NOT NULL,
    lag_days INTEGER NOT NULL CHECK (lag_days BETWEEN 0 AND 7),
    n INTEGER NOT NULL CHECK (n >= 0),
    pearson_r DOUBLE PRECISION,
    linear_slope DOUBLE PRECISION,
    r2_linear DOUBLE PRECISION,
    is_best_for_cohort BOOLEAN NOT NULL DEFAULT FALSE,
    exclusion_notes JSONB NOT NULL DEFAULT '{}'::JSONB,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT thi_step4_metrics_cohort_metric_lag_key
        UNIQUE (cohort, metric, lag_days)
);

CREATE INDEX IF NOT EXISTS thi_step4_metrics_cohort_best_idx
    ON thi_step4_metrics (cohort, is_best_for_cohort)
    WHERE is_best_for_cohort;
