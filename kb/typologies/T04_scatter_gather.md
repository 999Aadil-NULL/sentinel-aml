---
id: T04
name: Scatter-gather (split and recombine)
aliases:
- split-merge
evidence_requirements:
- fact: F9
  value: n_forwarding_50
  op: '>='
  threshold: 2
- fact: F9
  value: n_converging
  op: '>='
  threshold: 1
requires_evidence:
- two_hop_flow
sources:
- title: Altman et al. (2023), Realistic Synthetic Financial Transactions for Anti-Money Laundering Models (NeurIPS
    Datasets and Benchmarks), Section 3.2 and Figure 2
  url: https://arxiv.org/abs/2306.16424
- title: FATF (2018), Professional Money Laundering
  url: https://www.fatf-gafi.org/en/publications/Methodsandtrends/Professional-money-laundering.html
status: approved 2026-12-02; F9 requirements revised 2026-12-02 (definition fix, not label tuning)
---

# T04 Scatter-gather (split and recombine)

## Definition
Money leaves one account to several intermediaries, which then all pay one common destination. Splitting and recombining hides the direct link between source and destination.

## Red flags
- several receivers of this account pay the same onward account
- the onward payments follow within a short time and add up to a similar total

## What would weaken the hypothesis
- intermediaries do not share an onward destination

## What to check next
- two-hop flow: do this account's receivers converge on one account?
