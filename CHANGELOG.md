# Changelog

All notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/). Each release closes a milestone.

Versions before 0.4.0 were reconstructed from the merged pull requests.

## [0.4.0] - 2026-12-26

Milestone "ML in produzione": day-ahead load forecast with its full lifecycle
([spec 0002](docs/specs/0002-forecasting-mlops.md), [ML guide](docs/ml.md)). Demo data only.

### Added
- Spec 0002 for day-ahead load forecasting and MLOps (#18).
- Offline walk-forward backtest, data quality rules, XGBoost forecaster with a relative target, and reports
  across seeds (#19).
- MLflow tracking server in Docker Compose and a `ModelRegistry` with the `champion` alias; one experiment
  per demo world (#22).
- Daily forecast at 10:00 for the next day, an 8-week backfill after the first training, a fallback to the
  benchmark, and forecast API endpoints (#23).
- Monitoring: daily evaluation, rolling skill, Page-Hinkley, Kolmogorov-Smirnov on deseasonalized inputs,
  input quality, alarms over WebSocket (#24).
- Weekly and alarm-driven retraining in a separate thread, a challenger evaluated against the published
  forecasts, manual rollback with a pause of automatic promotions, and a ground-truth verification of the
  monitoring on demo data (#25).
- Previsione page in the dashboard: model history with rollback, hourly and daily charts, monitoring panel,
  optional comparison with the true drifts (#26).
- ML architecture and operations guide (`docs/ml.md`) and this changelog.

### Changed
- Demo speed option of one simulated hour per second for presentations (#20).

## [0.3.0] - 2026-12-24

### Added
- Extended demo simulator: weather (observations and forecasts), Italian calendar and drift families
  (covariate, concept, weather forecast, supply), with spec 0001 (#16, #17).

## [0.2.0] - 2026-12-23

### Added
- Data source selection at runtime (demo or real Terna data) with separate Postgres schemas, demo playback
  controls, and live updates over WebSocket (#14).

## [0.1.0] - 2026-12-23

### Added
- Project structure:
  - source-agnostic ingestion with the Terna source;
  - PostgreSQL with Alembic;
  - FastAPI with KPI aggregation and refresh;
  - React dashboard.
- Pre-commit and pre-push hooks, GitHub Actions CI with PostgreSQL and image publishing, PR and issue
  templates, Dependabot (#1).

[0.4.0]: https://github.com/giovannimele01/LiveDashboardEnergy/compare/e0d89c1...main
[0.3.0]: https://github.com/giovannimele01/LiveDashboardEnergy/compare/0cc52f3...e0d89c1
[0.2.0]: https://github.com/giovannimele01/LiveDashboardEnergy/compare/cc99a17...0cc52f3
[0.1.0]: https://github.com/giovannimele01/LiveDashboardEnergy/commits/cc99a17
