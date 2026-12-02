# Changelog

Strategy and guardrail changes only, each approved by Parker through the weekly review.

## v1.0.0 · 2026-12-02 · paper
- Initial build: trend-filtered momentum, 22-name universe, limits per `config/limits.yaml`.
- Paper mode only. No real orders possible (`state/mode` = paper, settings deny rules, guard hook).
