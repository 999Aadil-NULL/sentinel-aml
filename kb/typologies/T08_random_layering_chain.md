---
id: T08
name: Random layering chain
aliases:
- random walk
- chain
evidence_requirements:
- fact: F2
  value: n_receivers
  op: <=
  threshold: 3
- fact: F9
  value: n_forwarding_50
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

# T08 Random layering chain

## Definition
Money hops through a chain of accounts controlled by the same party without returning to the start. Each hop is unremarkable alone; the chain is what matters.

## Red flags
- onward payments from receivers within a short time, of similar size

## What would weaken the hypothesis
- receivers keep the money (no onward hop)

## What to check next
- two-hop flow; check shared control of the accounts in the chain
