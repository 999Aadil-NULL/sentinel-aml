---
id: T12
name: High-risk payment format use (virtual assets)
aliases:
- crypto
- bitcoin
evidence_requirements:
- fact: F4
  value: n_high_risk_format
  op: '>='
  threshold: 1
requires_evidence: []
sources:
- title: FATF (2020), Virtual Assets Red Flag Indicators of Money Laundering and Terrorist Financing
  url: https://www.fatf-gafi.org/en/publications/Methodsandtrends/Virtual-assets-red-flag-indicators.html
status: approved  # reviewed 2026-12-02
---

# T12 High-risk payment format use (virtual assets)

## Definition
Value moves through formats with weaker identification or faster cross-border reach, here Bitcoin in the dataset's payment-format field. On its own this is a risk factor, not a typology; it strengthens other patterns.

## Red flags
- a high share of the account's activity in the high-risk format
- conversion between the high-risk format and other formats
- high-risk format combined with many counterparties (T01, T02)

## What would weaken the hypothesis
- the customer is a known virtual-asset business with matching profile

## What to check next
- check the share of activity in the high-risk format versus the peer group (F7)
- combine with the counterparty pattern before naming a typology
