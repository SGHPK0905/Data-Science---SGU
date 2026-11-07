"""Pilot diagnostics and sensitivity experiments; never overwrite baseline runs."""

import json

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import norm

from .config import paths


def experiment_paths(root=None):
    baseline = paths(root)
    output = baseline["PROJECT_ROOT"] / "outputs" / "son_sensitivity"
    result = {"baseline": baseline, "root": output}
    for name in ("tables", "figures", "reports"):
        result[name] = output / name
        result[name].mkdir(parents=True, exist_ok=True)
    return result


def generate_health_scenarios(daily, seed):
    """Same fixed Poisson data-generating process as baseline notebook 06."""
    health = daily.copy()
    base = (
        np.log(30.0)
        + 0.12 * np.sin(2 * np.pi * health.dayofyear / 365.25)
        + np.where(health.dayofweek >= 5, -0.05, 0.0)
        + 0.01 * (health.TEMP - health.TEMP.median())
    )
    effects = {
        "no_effect": pd.Series(0.0, index=health.index),
        "lag0": np.log(1.0195) / 10 * health.pm25_lag0,
        "lag01": np.log(1.0195) / 10 * health.pm25_lag0
        + np.log(1.0131) / 10 * health.pm25_lag1,
    }
    rng = np.random.default_rng(seed)
    for scenario, effect in effects.items():
        mu = np.exp(base + effect)
        valid = mu.notna() & np.isfinite(mu)
        health[f"resp_cases_{scenario}"] = np.nan
        health.loc[valid, f"resp_cases_{scenario}"] = rng.poisson(mu[valid])
    return health


def calendar_residual_acf(calendar, observed_dates, residuals, max_lag=30):
    """Keep calendar gaps; do not concatenate residuals across missing days."""
    from statsmodels.tsa.stattools import acf

    series = pd.Series(np.nan, index=pd.DatetimeIndex(calendar))
    dates = pd.DatetimeIndex(observed_dates)
    if dates.duplicated().any():
        raise ValueError("Residual dates must be unique.")
    series.loc[dates] = np.asarray(residuals)
    values = acf(series.to_numpy(), nlags=max_lag, missing="conservative", fft=True)
    valid = series.notna()
    pairs = [
        int((valid & valid.shift(lag, fill_value=False)).sum())
        for lag in range(len(values))
    ]
    return (
        pd.DataFrame(
            {"lag_days": np.arange(len(values)), "acf": values, "valid_pairs": pairs}
        ),
        series,
    )


def _longest_complete_block(series):
    valid = series.notna()
    groups = valid.ne(valid.shift()).cumsum()
    blocks = [part for _, part in series.loc[valid].groupby(groups.loc[valid])]
    return max(blocks, key=len) if blocks else pd.Series(dtype=float)


def run_gam_sensitivity(
    root=None, seeds=range(20), time_df_per_year=(5, 7, 9), diagnostic_seed=42
):
    """Joint lag0+1 recovery for 3 scenarios; fixed exposure and Poisson outcomes."""
    import patsy
    import statsmodels.api as sm
    from statsmodels.stats.diagnostic import acorr_ljungbox
    from threadpoolctl import threadpool_limits

    p = experiment_paths(root)
    daily = pd.read_csv(
        p["baseline"]["WORK_DATA"] / "beijing_daily_exposure_working.csv",
        parse_dates=["datetime"],
    )
    daily = daily.sort_values("datetime").reset_index(drop=True)
    if not daily.datetime.diff().dropna().eq(pd.Timedelta(days=1)).all():
        raise ValueError("Daily calendar must be complete before creating lags.")
    for lag in range(8):
        daily[f"pm25_lag{lag}"] = daily["pm2.5"].shift(lag)
    daily["annual_sin"] = np.sin(2 * np.pi * daily.dayofyear / 365.25)
    daily["annual_cos"] = np.cos(2 * np.pi * daily.dayofyear / 365.25)
    required = ["TEMP", "DEWP", "time_index", "dayofweek"] + [
        f"pm25_lag{i}" for i in range(8)
    ]
    complete = daily.dropna(subset=required).copy()
    if len(complete) < 100:
        raise ValueError("Insufficient complete days for sensitivity fits.")
    seeds = tuple(int(seed) for seed in seeds)
    degrees = tuple(int(df) for df in time_df_per_year)
    if (
        len(set(seeds)) != len(seeds)
        or len(seeds) < 2
        or not degrees
        or min(degrees) < 4
    ):
        raise ValueError("Use at least two unique seeds and spline df/year >= 4.")
    truth = {"no_effect": (1.0, 1.0), "lag0": (1.0195, 1.0), "lag01": (1.0195, 1.0131)}
    draws = {
        seed: generate_health_scenarios(daily, seed)
        for seed in set(seeds) | {diagnostic_seed}
    }
    rows, diagnostics, acfs, residual_tables, block_tests = [], [], [], [], []
    n_years = daily.datetime.dt.year.nunique()
    with threadpool_limits(limits=1):
        for df_year in degrees:
            formula = (
                f"bs(time_index, df={df_year*n_years}, degree=3) + bs(TEMP, df=6, degree=3)"
                " + bs(DEWP, df=6, degree=3) + C(dayofweek) + annual_sin + annual_cos"
                " + pm25_lag0 + pm25_lag1"
            )
            X = patsy.dmatrix(formula, complete, return_type="dataframe")
            for seed in sorted(set(seeds) | {diagnostic_seed}):
                for scenario in truth:
                    y = draws[seed].loc[complete.index, f"resp_cases_{scenario}"]
                    model = sm.GLM(y, X, family=sm.families.Poisson()).fit()
                    if not model.converged:
                        raise RuntimeError(
                            f"Nonconvergent fit: seed={seed}, df={df_year}, scenario={scenario}"
                        )
                    phi = float(model.pearson_chi2 / model.df_resid)
                    if seed in seeds:
                        for i, term in enumerate(("pm25_lag0", "pm25_lag1")):
                            beta = float(model.params[term])
                            for covariance, factor in (
                                ("poisson", 1.0),
                                ("pearson_scaled", np.sqrt(max(1.0, phi))),
                            ):
                                se = float(model.bse[term]) * factor
                                lo, hi = np.exp(10 * (beta - 1.96 * se)), np.exp(
                                    10 * (beta + 1.96 * se)
                                )
                                rows.append(
                                    dict(
                                        seed=seed,
                                        time_df_per_year=df_year,
                                        scenario=scenario,
                                        term=term,
                                        covariance=covariance,
                                        n=len(y),
                                        RR_per_10ug=np.exp(10 * beta),
                                        CI_low=lo,
                                        CI_high=hi,
                                        p_value=2 * norm.sf(abs(beta / se)),
                                        true_RR=truth[scenario][i],
                                        truth_in_CI=bool(
                                            lo <= truth[scenario][i] <= hi
                                        ),
                                        beta_bias=beta
                                        - np.log(truth[scenario][i]) / 10,
                                        pearson_dispersion=phi,
                                    )
                                )
                    if seed == diagnostic_seed:
                        key = dict(
                            seed=seed, time_df_per_year=df_year, scenario=scenario
                        )
                        acf_table, residual_series = calendar_residual_acf(
                            daily.datetime, complete.datetime, model.resid_pearson
                        )
                        acfs.extend(
                            [{**key, **row} for row in acf_table.to_dict("records")]
                        )
                        diagnostics.append(
                            {
                                **key,
                                "n": len(y),
                                "pearson_dispersion": phi,
                                "mean_pearson_residual": float(
                                    np.mean(model.resid_pearson)
                                ),
                                "deviance": float(model.deviance),
                                "df_resid": float(model.df_resid),
                            }
                        )
                        residual_tables.append(
                            pd.DataFrame(
                                {
                                    **key,
                                    "datetime": complete.datetime.to_numpy(),
                                    "observed": y.to_numpy(),
                                    "fitted": np.asarray(model.fittedvalues),
                                    "pearson_residual": np.asarray(model.resid_pearson),
                                }
                            )
                        )
                        block = _longest_complete_block(residual_series)
                        lags = [lag for lag in (7, 14) if lag <= len(block) // 5]
                        if lags:
                            lb = acorr_ljungbox(
                                block.to_numpy(), lags=lags, return_df=True
                            )
                            block_tests.extend(
                                [
                                    {
                                        **key,
                                        "lag_days": int(lag),
                                        "block_days": len(block),
                                        "block_start": str(block.index.min()),
                                        "block_end": str(block.index.max()),
                                        "lb_stat": row.lb_stat,
                                        "lb_pvalue": row.lb_pvalue,
                                    }
                                    for lag, row in lb.iterrows()
                                ]
                            )
            print(
                f"GAM sensitivity: df/year={df_year}, {len(seeds)} seeds × 3 scenarios complete",
                flush=True,
            )
    results = pd.DataFrame(rows)
    summary = (
        results.groupby(["time_df_per_year", "scenario", "term", "covariance"])
        .agg(
            n_seeds=("seed", "nunique"),
            true_RR=("true_RR", "first"),
            mean_RR=("RR_per_10ug", "mean"),
            sd_RR=("RR_per_10ug", "std"),
            mean_beta_bias=("beta_bias", "mean"),
            coverage=("truth_in_CI", "mean"),
            rejection_rate=("p_value", lambda s: float((s < 0.05).mean())),
            mean_dispersion=("pearson_dispersion", "mean"),
        )
        .reset_index()
    )
    # Wilson intervals express Monte Carlo uncertainty in the coverage estimate.
    z = 1.96
    n = summary.n_seeds
    rate = summary.coverage
    center = (rate + z * z / (2 * n)) / (1 + z * z / n)
    half = z * np.sqrt(rate * (1 - rate) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    summary["coverage_mc_low"], summary["coverage_mc_high"] = (
        center - half,
        center + half,
    )
    tables = {
        "gam_sensitivity_draws": results,
        "gam_sensitivity_summary": summary,
        "gam_residual_diagnostics": pd.DataFrame(diagnostics),
        "gam_residual_acf": pd.DataFrame(acfs),
        "gam_ljungbox_contiguous_block": pd.DataFrame(block_tests),
        "gam_diagnostic_residuals": pd.concat(residual_tables, ignore_index=True),
    }
    for name, table in tables.items():
        table.to_csv(p["tables"] / f"{name}.csv", index=False)
    fig, axes = plt.subplots(1, 2, figsize=(13, 4))
    for scenario in truth:
        for term, ax in zip(("pm25_lag0", "pm25_lag1"), axes):
            r = summary.query(
                'scenario == @scenario and term == @term and covariance == "poisson"'
            )
            ax.errorbar(
                r.time_df_per_year,
                r.mean_RR,
                yerr=r.sd_RR,
                marker="o",
                capsize=3,
                label=scenario,
            )
            ax.set(
                title=term,
                xlabel="Time spline df/year",
                ylabel="Mean RR ± between-seed SD",
            )
            ax.axhline(1, color="gray", ls="--")
            ax.legend()
    fig.suptitle(
        "Synthetic outcomes — pilot sensitivity across seeds and spline settings"
    )
    fig.tight_layout()
    fig.savefig(p["figures"] / "gam_sensitivity_recovery.png", dpi=170)
    plt.close(fig)
    plot_df = 7 if 7 in degrees else degrees[0]
    residuals = tables["gam_diagnostic_residuals"].query(
        'time_df_per_year == @plot_df and scenario == "lag01"'
    )
    fig, axes = plt.subplots(1, 3, figsize=(15, 4))
    _, calendar_residuals = calendar_residual_acf(
        daily.datetime, residuals.datetime, residuals.pearson_residual
    )
    axes[0].plot(calendar_residuals.index, calendar_residuals.values, lw=0.6)
    axes[0].set(title="Pearson residuals (calendar gaps retained)")
    axes[1].scatter(residuals.fitted, residuals.pearson_residual, s=5, alpha=0.4)
    axes[1].set(xlabel="Fitted count", ylabel="Pearson residual")
    ac = tables["gam_residual_acf"].query(
        'time_df_per_year == @plot_df and scenario == "lag01"'
    )
    axes[2].stem(ac.lag_days, ac.acf)
    axes[2].set(
        xlabel="Calendar lag (days)", ylabel="ACF", title="Gap-aware residual ACF"
    )
    fig.tight_layout()
    fig.savefig(p["figures"] / "gam_residual_diagnostics.png", dpi=170)
    plt.close(fig)
    (p["root"] / "gam_sensitivity_config.json").write_text(
        json.dumps(
            {
                "seeds": seeds,
                "time_df_per_year": degrees,
                "diagnostic_seed": diagnostic_seed,
                "n_complete_days": len(complete),
                "synthetic_health": True,
                "design": "Fixed observed exposure; joint lag0+1; fixed baseline Poisson generator; same complete days for all fits",
                "limits": "Finite-seed pilot is not a coverage guarantee. No overdispersed/serially correlated outcome generator tested. Ljung-Box only on longest contiguous residual block; approximate exploratory p-values.",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "summary": summary,
        "diagnostics": tables["gam_residual_diagnostics"],
        "ljungbox": tables["gam_ljungbox_contiguous_block"],
    }


def analyze_loco_errors(root=None):
    """Compare saved ET/Persistence forecasts on identical test observations."""
    from .ml_models import regression_metrics
    from .feature_engineering import forecasting_features, within_years

    p = experiment_paths(root)
    baseline = p["baseline"]
    multi = pd.read_csv(
        baseline["WORK_DATA"] / "five_cities_standardized_working.csv",
        parse_dates=["datetime"],
    )
    prepared = {
        city: forecasting_features(part.rename(columns={"pm25": "pm2.5"}))
        for city, part in multi.groupby("city_id")
    }
    rows = []
    for city, features in prepared.items():
        source = pd.concat(
            [part for other, part in prepared.items() if other != city],
            ignore_index=True,
        )
        train = within_years(source, 2010, 2012)
        for horizon in (1, 24):
            threshold = float(train[f"target_t{horizon}"].quantile(0.95))
            files = {
                model: pd.read_csv(
                    baseline["WORK_PRED"] / f"loco_{city}_t{horizon}_{model}_test.csv",
                    parse_dates=["datetime", "target_datetime"],
                )
                for model in ("ExtraTrees", "Persistence")
            }
            left, right = files["ExtraTrees"], files["Persistence"]
            if not left[["city_id", "datetime", "target_datetime"]].equals(
                right[["city_id", "datetime", "target_datetime"]]
            ) or not np.allclose(left.actual_pm25, right.actual_pm25):
                raise ValueError(
                    f"Mismatched model comparison samples: {city}, t+{horizon}"
                )
            availability = features[["datetime", "pm2.5", "pm2.5_lag_24h"]].copy()
            for model, frame in files.items():
                frame = frame.merge(availability, on="datetime", validate="one_to_one")
                masks = {
                    "all": np.ones(len(frame), dtype=bool),
                    "peak_train_p95": frame.actual_pm25.ge(threshold),
                    "current_pm_observed": frame["pm2.5"].notna(),
                    "current_pm_missing": frame["pm2.5"].isna(),
                }
                for period, mask in masks.items():
                    part = frame.loc[mask]
                    if part.empty:
                        continue
                    error = part.predicted_pm25 - part.actual_pm25
                    rows.append(
                        {
                            "city": city,
                            "horizon_hours": horizon,
                            "model": model,
                            "group": period,
                            "train_p95_threshold": threshold,
                            **regression_metrics(part.actual_pm25, part.predicted_pm25),
                            "bias": float(error.mean()),
                            "underprediction_rate": float((error < 0).mean()),
                            "missing_current_pm_fraction": float(
                                frame["pm2.5"].isna().mean()
                            ),
                        }
                    )
    metrics = pd.DataFrame(rows)
    paired = metrics.pivot(
        index=["city", "horizon_hours", "group"],
        columns="model",
        values=["MAE", "RMSE"],
    ).reset_index()
    paired.columns = ["_".join(str(c) for c in col if c) for col in paired.columns]
    paired["RMSE_improvement_pct"] = (
        100
        * (paired.RMSE_Persistence - paired.RMSE_ExtraTrees)
        / paired.RMSE_Persistence
    )
    quality = pd.read_csv(baseline["WORK_TABLE"] / "five_cities_quality_report.csv")[
        ["city", "missing_pct"]
    ]
    paired = paired.merge(quality, on="city", validate="many_to_one")
    metrics.to_csv(p["tables"] / "loco_error_groups.csv", index=False)
    paired.to_csv(p["tables"] / "loco_model_comparison.csv", index=False)
    fig, axes = plt.subplots(1, 2, figsize=(13, 4))
    for h, ax in zip((1, 24), axes):
        data = paired.query('horizon_hours == @h and group == "all"')
        ax.bar(
            data.city,
            data.RMSE_improvement_pct,
            color=np.where(data.RMSE_improvement_pct >= 0, "#28856b", "#c45a50"),
        )
        ax.axhline(0, color="gray")
        ax.set(title=f"LOCO t+{h}", ylabel="ET RMSE improvement over Persistence (%)")
        ax.tick_params(axis="x", rotation=20)
    fig.tight_layout()
    fig.savefig(p["figures"] / "loco_relative_rmse.png", dpi=170)
    plt.close(fig)
    return {"groups": metrics, "comparison": paired}


def write_review_report(root=None):
    """Write a team handoff from the measured pilot outputs, without editing the proposal."""
    p = experiment_paths(root)
    summary = pd.read_csv(p["tables"] / "gam_sensitivity_summary.csv")
    diagnostics = pd.read_csv(p["tables"] / "gam_residual_diagnostics.csv")
    ljungbox = pd.read_csv(p["tables"] / "gam_ljungbox_contiguous_block.csv")
    comparison = pd.read_csv(p["tables"] / "loco_model_comparison.csv")
    groups = pd.read_csv(p["tables"] / "loco_error_groups.csv")
    config = json.loads(
        (p["root"] / "gam_sensitivity_config.json").read_text(encoding="utf-8")
    )
    poisson = summary.query('covariance == "poisson"')
    lag01 = poisson.query('scenario == "lag01"')

    def markdown_table(frame, columns):
        lines = [
            "| " + " | ".join(columns) + " |",
            "| " + " | ".join("---" for _ in columns) + " |",
        ]
        for _, row in frame[columns].iterrows():
            values = [
                (
                    f"{value:.5f}"
                    if isinstance(value, (float, np.floating))
                    else str(value)
                )
                for value in row
            ]
            lines.append("| " + " | ".join(values) + " |")
        return "\n".join(lines)

    total = comparison.query('group == "all"')
    peak = groups.query('group == "peak_train_p95" and model == "ExtraTrees"')
    missing = groups.query('group == "current_pm_missing" and model == "ExtraTrees"')
    body = f"""# Bàn giao phần Sơn: thử nghiệm GAM và phân tích LOCO

## Phạm vi đã chạy

- {len(config['seeds'])} seed × {len(config['time_df_per_year'])} cấu hình time spline × 3 kịch bản synthetic.
- Time spline df/năm: {config['time_df_per_year']}; cùng {config['n_complete_days']} ngày đủ dữ liệu để so sánh.
- Joint lag0+lag1; giữ generator Poisson và exposure quan sát cố định như baseline.
- Diagnostics riêng seed {config['diagnostic_seed']}; đọc predictions LOCO đã lưu để phân tích sai số, không huấn luyện/chọn lại model bằng test.
- Baseline trong `outputs/son_baseline` được giữ nguyên. Kết quả thử ở `outputs/son_sensitivity`.

## GAM: kết quả và cách diễn giải

Kịch bản lag01 có RR trung bình gần RR giả định 1.0195 (lag0) và 1.0131 (lag1),
ít thay đổi giữa các cấu hình spline đang thử. Đây là kiểm tra recovery trên dữ liệu mô phỏng,
không phải ước lượng nguy cơ sức khỏe Bắc Kinh.

{markdown_table(lag01, ['time_df_per_year','term','true_RR','mean_RR','sd_RR','coverage','coverage_mc_low','coverage_mc_high'])}

Coverage thực nghiệm trên tất cả nhóm Poisson nằm trong khoảng {poisson.coverage.min():.0%}–{poisson.coverage.max():.0%}.
Coverage là tỷ lệ CI chứa tham số mô phỏng thật; không phải độ chính xác dự báo.
Các cột coverage_mc_low/high là khoảng Wilson thể hiện bất định Monte Carlo do số seed nhỏ.
Không chọn cấu hình spline vì p-value hoặc coverage nhìn đẹp nhất. Cần mở rộng seed trước khi đánh giá calibration cuối.

Diagnostics seed {config['diagnostic_seed']} có Pearson dispersion {diagnostics.pearson_dispersion.min():.3f}–{diagnostics.pearson_dispersion.max():.3f}.
ACF giữ vị trí ngày thiếu trên lịch, không nén các ngày lại gần nhau.
Ljung–Box chỉ tính trên đoạn residual liên tục dài nhất ({int(ljungbox.block_days.iloc[0])} ngày);
p-value nhỏ nhất trong lượt kiểm tra là {ljungbox.lb_pvalue.min():.3f}.
Chưa thấy tín hiệu tự tương quan rõ theo kiểm tra thăm dò này, nhưng không đủ để kết luận residual độc lập trên toàn kỳ.
P-value chưa được hiệu chỉnh cho nhiều kiểm định và chưa được hiệu chuẩn riêng cho spline-GLM.

Chưa thử generator Negative Binomial/overdispersion, ca bệnh tự tương quan, thay baseline số ca hoặc cường độ effect.
Không dùng kết quả Poisson pilot để khẳng định mô hình bền với các tình huống đó.

## LOCO: thành phố nào tốt/xấu hơn Persistence?

RMSE_improvement_pct = 100 × (RMSE_Persistence − RMSE_ExtraTrees) / RMSE_Persistence.
Số dương là ET tốt hơn, số âm là ET kém hơn. So sánh dùng đúng cùng quan sát test cho hai model.

{markdown_table(total, ['city','horizon_hours','RMSE_ExtraTrees','RMSE_Persistence','RMSE_improvement_pct'])}

Ở t+1, Bắc Kinh và Shenyang là hai fold cần ưu tiên rà soát. Ở t+24, Chengdu vẫn thua Persistence.
Các kết quả này là mô tả trên test đã mở, không phải bằng chứng về chênh lệch có ý nghĩa thống kê;
mọi cải tiến model tiếp theo cần quyết định trên validation và đánh giá bằng holdout mới nếu cần kết luận xác nhận.

### Vùng ô nhiễm cao

Ngưỡng P95 được tính từ train của 4 thành phố nguồn trong từng fold/horizon, không tính từ city test.
Vì vậy ngưỡng và số mẫu khác nhau giữa các thành phố; một số nhóm peak có rất ít mẫu.
Sai số tổng thể tốt hơn chưa có nghĩa là model bắt tốt đỉnh ô nhiễm.

{markdown_table(peak, ['city','horizon_hours','train_p95_threshold','n','RMSE','bias','underprediction_rate'])}

Bias = predicted − actual; bias âm và underprediction_rate cao cho thấy dự báo thấp.
Cần chú ý khả năng làm phẳng đỉnh ở t+24, đặc biệt trước khi đưa ra nhận định về cảnh báo sớm.
Chưa có đánh giá phân loại/cảnh báo y tế hoặc tối ưu ngưỡng cảnh báo.

### Lúc thiếu PM2.5 hiện tại

Nhóm này chỉ có {int(missing.n.min())}–{int(missing.n.max())} quan sát/city/horizon,
chiếm {missing.missing_current_pm_fraction.min():.2%}–{missing.missing_current_pm_fraction.max():.2%} mẫu test được đánh giá.
Persistence ở đây dùng median train, nên đây là so sánh với baseline có cơ chế fallback cụ thể.
Tỷ lệ thiếu của toàn raw 2010–2015 không đồng nhất với tỷ lệ thiếu trên test đã lọc target.
Không kết luận missingness gây ra chênh lệch model chỉ từ các bảng mô tả.

## Việc cần thống nhất với nhóm trước khi đóng phần Sơn

1. **Chương 3 / Exp 3:** báo cáo hiện còn kịch bản cũ baseline 25, Negative Binomial alpha 0.05,
   trọng số lag0–5; notebook hiện dùng baseline 30, Poisson, tác động thật lag0+1 và scan lag0–7.
   Nhóm phải chọn thiết kế cuối rồi đồng bộ cả code và báo cáo. Pilot này chưa hoàn thành các sensitivity của kịch bản NB cũ.
2. **Exp 2 / RQ2:** GAM PM2.5 với smooth khí tượng/thời gian chưa được thực hiện bởi notebook 07/10.
   GAM sức khỏe mô phỏng không thay thế thí nghiệm đó. Cần triển khai riêng hoặc được nhóm thống nhất chỉnh phạm vi.
3. **Split:** mô tả 70/15/15 trong nháp cần đồng bộ với split thực 2010–12 / 2013 / 2014;
   LOCO dùng 2014–15 tại city giữ lại. Không ghi test chưa mở vì baseline đã được đánh giá.
4. **Hiếu:** còn tuning/ablation và Linear Regression theo Exp 4; dùng validation để quyết định thay đổi.
5. **Phương:** xác nhận data dictionary, bộ feature, coverage và chính sách missing dùng chung.
6. **Tiến/Quân:** lấy bảng/hình được duyệt để viết phương pháp/kết quả; giữ nhãn synthetic và các giới hạn trên.

## Chạy lại

Từ Project: `python scripts/run_son_notebooks.py 10`.
Cần đã có output daily exposure của notebook 06, dữ liệu chuẩn hóa của 08 và predictions của 09.
Các tham số seed/spline ở cell gọi hàm trong notebook 10.

Tài liệu phương pháp: [ACF và missing](https://www.statsmodels.org/stable/generated/statsmodels.tsa.stattools.acf.html),
[Ljung–Box](https://www.statsmodels.org/stable/generated/statsmodels.stats.diagnostic.acorr_ljungbox.html).
"""
    destination = p["reports"] / "SON_GAM_LOCO_REVIEW.md"
    destination.write_text(body, encoding="utf-8")
    return destination
